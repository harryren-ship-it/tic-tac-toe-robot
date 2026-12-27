// UNO R3, PCA9685 at 0x40, 50 Hz, CH0..CH3; CH4 remains off. Only Wire is required.
#include <Wire.h>

const uint8_t AXES = 4, PCA = 0x40;
// Per-axis teaching bounds for initial writes and manual steps.
const uint16_t CAL_MIN_US[AXES] = {1000, 1000, 500, 800};
const uint16_t CH2_PROBE_MIN = 300;
const uint16_t CAL_MAX_US[AXES] = {2500, 2700, 2000, 2000};
// Outer checks for user-provided run limits, separate from manual calibration.
const uint16_t RUN_MIN_US[AXES] = {1000, 1000, 520, 945};
const uint16_t RUN_MAX_US[AXES] = {2400, 2520, 2000, 2000};
// Only this bench-confirmed initial pose may bypass individual CALSTART.
const uint16_t TEACH_HOME[AXES] = {2400, 2130, 520, 945};
const unsigned long WATCHDOG_MS = 1500;
uint16_t lowerUs[AXES], upperUs[AXES], currentUs[AXES], fromUs[AXES], toUs[AXES];
bool available = false, armed = false, moving = false, held = false;
bool calibrating = false, calOutput = false;
uint8_t lowCell = 0;
bool highTarget = false;
const uint8_t PICK_SITE = 10, TEACH_MAG_PIN = 9;
const unsigned long MAX_ON_TIME = 50000UL;
unsigned long magnetSince = 0;
unsigned long calLastWrite = 0;
bool magnet = false, activeHigh = true;
uint8_t magPin = 0;
unsigned long lastId = 0, started = 0, durationMs = 0, lastBeat = 0, lastFrame = 0;
char input[142];
uint8_t used = 0;
bool overflow = false;

bool regWrite(uint8_t reg, uint8_t value) {
  Wire.beginTransmission(PCA);
  Wire.write(reg);
  Wire.write(value);
  return Wire.endTransmission() == 0;
}

bool initPwm() {
  Wire.begin();
  Wire.setWireTimeout(5000, true);
  // Disable stale PWM before changing the oscillator. Enable individual
  // channels only after an explicit ARM or teaching command.
  if (!regWrite(0xFD, 0x10) || !regWrite(0, 0x30) ||
      !regWrite(0xFE, 121) || !regWrite(0, 0x20)) return false;
  delay(5);
  return regWrite(0, 0xA0);
}

uint16_t pulseTicks(uint8_t ch, uint16_t us) {
  uint32_t scaled = (uint32_t)us * 25;
  if (ch == 2 && us < CAL_MIN_US[2]) {
    uint16_t rounded = (scaled + 61) / 122;
    return rounded < 62 ? 62 : rounded;
  }
  return scaled / 122;
}

bool applyFrame(const uint16_t *values) {
  Wire.beginTransmission(PCA);
  Wire.write(0x06);
  for (uint8_t i = 0; i < AXES; ++i) {
    uint16_t ticks = pulseTicks(i, values[i]);
    Wire.write(0);
    Wire.write(0);
    Wire.write((uint8_t)ticks);
    Wire.write((uint8_t)(ticks >> 8));
  }
  if (Wire.endTransmission() != 0) {
    if (calibrating && magnet) setMag(false);
    available = false;
    moving = false;
    held = true;
    Serial.println(F("FAULT I2C"));
    return false;
  }
  memcpy(currentUs, values, sizeof(currentUs));
  return true;
}

void setMag(bool on) {
  if (on && !magnet) magnetSince = millis();
  magnet = on;
  if (magPin == TEACH_MAG_PIN && activeHigh) analogWrite(magPin, on ? 255 : 0);
  else digitalWrite(magPin, on == activeHigh ? HIGH : LOW);
}

void errorReply(unsigned long id, const __FlashStringHelper *reason) {
  Serial.print(F("ERR "));
  Serial.print(id);
  Serial.print(' ');
  Serial.println(reason);
}

void done() {
  Serial.print(F("DONE "));
  Serial.println(lastId);
}

void stopMotion(unsigned long id) {
  moving = false;
  held = true;
  if (calibrating) setMag(false);
  Serial.print(F("HALT "));
  Serial.print(id);
  for (uint8_t i = 0; i < AXES; ++i) {
    Serial.print(' ');
    Serial.print(currentUs[i]);
  }
  Serial.print(' ');
  Serial.println((int)magnet);
}

// Teaching is independent of the motion planner.
void calibrateOne(bool first, bool probe, unsigned long id, unsigned long ch, unsigned long us) {
  if (ch >= AXES) { errorReply(id, F("LIMIT")); return; }
  const bool extended = ch == 2 && us < CAL_MIN_US[2];
  if (us < (extended && !first ? CH2_PROBE_MIN : CAL_MIN_US[ch]) || us > CAL_MAX_US[ch]) {
    errorReply(id, F("LIMIT")); return;
  }
  const bool descending = extended && us < currentUs[ch];
  if (probe != descending || (probe && us + 5 != currentUs[ch])) {
    errorReply(id, F("PROBE")); return;
  }
  int delta = abs((int)us - (int)currentUs[ch]);
  if (first ? currentUs[ch] != 0 : (currentUs[ch] == 0 || (delta != 5 && delta != 10))) {
    errorReply(id, F("STEP")); return;
  }
  if (calOutput && millis() - calLastWrite < (probe ? 1000UL : 250UL)) {
    errorReply(id, F("RATE")); return;
  }
  uint16_t ticks = pulseTicks(ch, us);
  Wire.beginTransmission(PCA);
  Wire.write((uint8_t)(0x06 + 4 * ch));
  Wire.write((uint8_t)0);
  Wire.write((uint8_t)0);
  Wire.write((uint8_t)ticks);
  Wire.write((uint8_t)(ticks >> 8));
  if (Wire.endTransmission() != 0) {
    available = false;
    Serial.println(F("FAULT I2C"));
    return;
  }
  currentUs[ch] = us;
  lowCell = 0;
  calLastWrite = millis();
  calOutput = true;
  Serial.print(F("CALOK ")); Serial.print(id);
  Serial.print(' '); Serial.print(ch);
  Serial.print(' '); Serial.println(us);
}

// Single supervised move. Never start from an unknown or stale command pose.
void teachingMove(const unsigned long *fields, uint8_t n, bool home, bool high) {
  const unsigned long id = fields[0];
  const uint8_t count = home ? 1 + AXES : 2 + 2 * AXES;
  if (!available || !calOutput || id <= lastId || (n != count && n != count + 1) ||
      (!home && (fields[1] < 1 || fields[1] > PICK_SITE)) || millis() - calLastWrite < 250) {
    errorReply(id, F("CAL_LOCK")); return;
  }
  unsigned long speed = 100;
  if (n > count) {
    speed = fields[count];
    const bool fromBoard = home && highTarget && lowCell >= 1 && lowCell < PICK_SITE;
    const bool toPick = high && fields[1] == PICK_SITE &&
                        memcmp(currentUs, TEACH_HOME, sizeof(currentUs)) == 0;
    const bool emptyLeg = !magnet && (fromBoard || toPick) &&
                          (speed == 150 || speed == 200 || speed == 300);
    // Only the high-to-high transfer can run faster with the magnet on.
    const bool transfer = high && highTarget && lowCell == PICK_SITE &&
                          fields[1] < PICK_SITE && speed == 150;
    if (!emptyLeg && !transfer) {
      errorReply(id, F("SPEED")); return;
    }
  }
  uint16_t delta = 0;
  for (uint8_t i = 0; i < AXES; ++i) {
    const unsigned long target = home ? TEACH_HOME[i] : fields[2 + AXES + i];
    if (!currentUs[i] || fields[(home ? 1 : 2) + i] != currentUs[i]) {
      errorReply(id, F("START_MISMATCH")); return;
    }
    // Only the measured right column may use the sub-500 range on recall.
    const uint16_t floorUs = (!home && i == 2 && fields[1] % 3 == 0) ? 425 : CAL_MIN_US[i];
    if (target < floorUs || target > CAL_MAX_US[i]) {
      errorReply(id, F("LIMIT")); return;
    }
    fromUs[i] = currentUs[i];
    toUs[i] = target;
    uint16_t distance = abs((int)toUs[i] - (int)fromUs[i]);
    if (distance > delta) delta = distance;
  }
  lastId = id;
  lowCell = home ? 0 : fields[1];
  highTarget = high;
  // Per-command scaling only. Preserve minimum times and smoothstep interpolation.
  unsigned long scaled = ((home ? 2000UL : 1500UL) * delta + speed - 1) / speed;
  durationMs = max((home ? 1200UL : 800UL), scaled);
  started = lastFrame = lastBeat = millis();
  moving = true;
}

void command(char *line) {
  char *cmd = strtok(line, " ");
  if (!cmd) return;
  if (!strcmp(cmd, "HELLO") || !strcmp(cmd, "CALHELLO")) {
    if (!available) Serial.println(F("FAULT I2C"));
    else if (armed || calOutput) Serial.println(F("FAULT ALREADY_ARMED"));
    else {
      lastId = 0;
      calibrating = !strcmp(cmd, "CALHELLO");
      Serial.println(calibrating ? F("CAL4 9") : F("ARM4 1"));
    }
    return;
  }
  if (!strcmp(cmd, "PING")) {
    lastBeat = millis();
    Serial.println(F("PONG"));
    return;
  }
  const uint8_t armFields = 3 + AXES * 3;
  unsigned long fields[armFields];
  uint8_t n = 0;
  for (char *word = strtok(NULL, " "); word; word = strtok(NULL, " ")) {
    if (n >= armFields || strlen(word) > 8 || strspn(word, "0123456789") != strlen(word)) {
      errorReply(0, F("FORMAT"));
      return;
    }
    fields[n++] = strtoul(word, NULL, 10);
  }
  if (!n || !fields[0]) { errorReply(0, F("ID")); return; }
  unsigned long id = fields[0];
  if (calibrating) {
    if (!strcmp(cmd, "STOP") && n == 1) {
      stopMotion(id);
      return;
    }
    if (moving || held) { errorReply(id, F("CAL_LOCK")); return; }
    if (!strcmp(cmd, "CALMAG")) {
      if (!available || !calOutput || n != 2 || id <= lastId ||
          (fields[1] != 0 && fields[1] != 100) ||
          (fields[1] == 100 && (lowCell != PICK_SITE || highTarget || magnet))) {
        errorReply(id, F("MAG_LOCK")); return;
      }
      lastId = id;
      lastBeat = millis();
      setMag(fields[1] == 100);
      Serial.print(F("MAGOK ")); Serial.print(id);
      Serial.print(' '); Serial.println(fields[1]);
      return;
    }
    const bool returning = !strcmp(cmd, "CALRETURN");
    const bool high = !strcmp(cmd, "CALHIGH");
    if (returning || high || !strcmp(cmd, "CALLOW")) {
      if (magnet && (returning || n < 2 || (!high && fields[1] == PICK_SITE))) {
        errorReply(id, F("MAG_LOCK")); return;
      }
      teachingMove(fields, n, returning, high);
      return;
    }
    if (magnet) { errorReply(id, F("MAG_LOCK")); return; }
    const bool support = !strcmp(cmd, "CALHOLD");
    if (support || !strcmp(cmd, "CALHOME")) {
      if (!available || calOutput || id <= lastId || n != AXES + 1) {
        errorReply(id, F("CAL_LOCK")); return;
      }
      uint16_t initial[AXES];
      for (uint8_t i = 0; i < AXES; ++i) {
        if (fields[i+1] < CAL_MIN_US[i] || fields[i+1] > CAL_MAX_US[i]) {
          errorReply(id, F("LIMIT")); return;
        }
        if (!support && fields[i+1] != TEACH_HOME[i]) {
          errorReply(id, F("HOME_MISMATCH")); return;
        }
        initial[i] = fields[i+1];
      }
      lastId = id;
      if (!applyFrame(initial)) return;
      calOutput = true;
      calLastWrite = millis();
      Serial.print(support ? F("HOLDOK ") : F("HOMEOK ")); Serial.print(id);
      for (uint8_t i = 0; i < AXES; ++i) {
        Serial.print(' '); Serial.print(currentUs[i]);
      }
      Serial.println();
      return;
    }
    const bool probe = !strcmp(cmd, "CALPROBE");
    if (!available || id <= lastId || n != 3 ||
        (!probe && strcmp(cmd, "CALSTART") && strcmp(cmd, "CALSTEP"))) {
      errorReply(id, F("CAL_LOCK")); return;
    }
    lastId = id;
    calibrateOne(!strcmp(cmd, "CALSTART"), probe, id, fields[1], fields[2]);
    return;
  }
  if (!strcmp(cmd, "STOP") && n == 1) {
    if (id > lastId) lastId = id;
    stopMotion(id);
    return;
  }
  if (id <= lastId) { errorReply(id, F("STALE")); return; }
  if (!available || moving) { errorReply(id, F("BUSY_OR_FAULT")); return; }
  lastId = id;
  lastBeat = millis();
  if (!strcmp(cmd, "ARM") && n == armFields && !armed) {
    if (fields[1] < 2 || fields[1] > 12 || fields[2] > 1) {
      errorReply(id, F("PIN")); return;
    }
    for (uint8_t i = 0; i < AXES; ++i) {
      unsigned long lo = fields[3+i*3], hi = fields[4+i*3], pos = fields[5+i*3];
      if (lo < RUN_MIN_US[i] || hi > RUN_MAX_US[i] || lo >= hi || pos < lo || pos > hi) {
        errorReply(id, F("LIMIT")); return;
      }
      lowerUs[i] = lo;
      upperUs[i] = hi;
      toUs[i] = pos;
    }
    magPin = fields[1];
    activeHigh = fields[2];
    setMag(false);
    pinMode(magPin, OUTPUT);
    if (!applyFrame(toUs)) return;
    armed = true;
    held = false;
    done();
    return;
  }
  if (!armed) { errorReply(id, F("LOCKED")); return; }
  if (!strcmp(cmd, "RESUME") && n == 1 && held) {
    held = false;
    done();
    return;
  }
  if (!strcmp(cmd, "MAG") && n == 2 && fields[1] <= 1 && (!held || !fields[1])) {
    setMag(fields[1]);
    done();
    return;
  }
  if (held) { errorReply(id, F("HELD")); return; }
  if (!strcmp(cmd, "MOVE") && n == 2 + AXES) {
    if (fields[1] < 300 || fields[1] > 75000UL) {
      errorReply(id, F("DURATION")); return;
    }
    for (uint8_t i = 0; i < AXES; ++i) {
      unsigned long v = fields[2+i];
      if (v < lowerUs[i] || v > upperUs[i] ||
          fields[1] < 3UL * abs((int)v - (int)currentUs[i])) {
        errorReply(id, F("LIMIT")); return;
      }
      fromUs[i] = currentUs[i];
      toUs[i] = v;
    }
    durationMs = fields[1];
    started = lastFrame = millis();
    moving = true;
    return;
  }
  errorReply(id, F("FORMAT"));
}

void setup() {
  magPin = TEACH_MAG_PIN;
  digitalWrite(magPin, LOW);
  pinMode(magPin, OUTPUT);
  setMag(false);
  Serial.begin(115200);
  available = initPwm();
  Serial.println(available ? F("READY 1") : F("FAULT I2C"));
}

void loop() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      input[used] = 0;
      if (overflow) errorReply(0, F("FORMAT"));
      else command(input);
      used = 0;
      overflow = false;
    } else if (c != '\r') {
      if (used >= sizeof(input)-1 || c < 32 || c > 126) overflow = true;
      else input[used++] = c;
    }
  }
  unsigned long now = millis();
  if (magnet && now - magnetSince >= MAX_ON_TIME) {
    setMag(false);
    stopMotion(0);
    Serial.println(F("FAULT MAG_TIMEOUT"));
    return;
  }
  if ((armed && !held && now - lastBeat > WATCHDOG_MS) ||
      (calibrating && (moving || magnet) && now - lastBeat > 600UL)) {
    stopMotion(0);
    return;
  }
  if (!moving || now - lastFrame < 20) return;
  lastFrame = now;
  unsigned long elapsed = now - started;
  if (elapsed >= durationMs) {
    moving = false;
    if (!applyFrame(toUs)) return;
    if (calibrating) {
      calLastWrite = millis();
      Serial.print(highTarget ? F("HIGHOK ") : (lowCell ? F("LOWOK ") : F("RETURNOK ")));
      Serial.print(lastId);
      if (lowCell) { Serial.print(' '); Serial.print(lowCell); }
      for (uint8_t i = 0; i < AXES; ++i) {
        Serial.print(' '); Serial.print(currentUs[i]);
      }
      Serial.println();
    } else done();
    return;
  }
  float t = (float)elapsed / durationMs;
  float fraction = t * t * (3 - 2 * t);
  uint16_t frame[AXES];
  for (uint8_t i = 0; i < AXES; ++i)
    frame[i] = (uint16_t)(fromUs[i] + ((int)toUs[i] - (int)fromUs[i]) * fraction + 0.5f);
  applyFrame(frame);
}
