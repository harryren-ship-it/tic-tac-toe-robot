from PyQt5.QtCore import QIODevice
from PyQt5.QtSerialPort import QSerialPort, QSerialPortInfo


def ports():
    return [info.portName() for info in QSerialPortInfo.availablePorts()]


class SerialLink:
    def __init__(self, name):
        self.port = QSerialPort()
        self.port.setPortName(name)
        self.port.setBaudRate(115200)
        if not self.port.open(QIODevice.ReadWrite):
            raise OSError(self.port.errorString())
        self.buffer = bytearray()

    def write(self, line):
        data = (line + "\n").encode("ascii")
        if self.port.write(data) != len(data):
            raise OSError(self.port.errorString())

    def read(self):
        if self.port.error() in (QSerialPort.ResourceError, QSerialPort.DeviceNotFoundError,
                                QSerialPort.ReadError, QSerialPort.WriteError):
            raise OSError(self.port.errorString())
        self.buffer.extend(bytes(self.port.readAll()))
        rows = self.buffer.split(b"\n")
        self.buffer = rows.pop()
        if len(self.buffer) > 200:
            raise OSError("串口帧过长")
        return [row.decode("ascii").strip() for row in rows if row.strip()]

    def close(self):
        self.port.close()
