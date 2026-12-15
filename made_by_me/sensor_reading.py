"""
MADE BY ME (Marc Soria Ponseti)

Reads the values that the Arduino sends through the USB port.
This code comes from the data_acq() function of my "EMG Dataset" notebook.
"""
import serial
import time

port = "COM3" #port connecting laptop to Arduino
baud = 115200 #bauds or bits per second (same value as used in Arduino)


def connect(port=port, baud=baud):
    """
    FUNCTION: Opens the connection between Python and the Arduino
    ARGUMENTS:
       -port: port where the Arduino is connected
       -baud: bits per second (same value as used in Arduino)
    RETURN: The serial connection
    """
    ser = serial.Serial(port, baud, timeout=1) #connecting Python to port and therefore the Arduino signal, timeout=1 to wait for serial data
    time.sleep(2) #gives the port and the Arduino 2 seconds to refresh when conection is established
    return ser


def read_value(ser):
    """
    FUNCTION: Reads one value sent by the Arduino
    ARGUMENTS:
       -ser: serial connection returned by connect()
    RETURN: The value as an integer, or None if the line was not a number
    """
    info = ser.readline().decode("utf-8").strip() #data converted into binary format

    if info.isdigit(): #making sure only numerical values are being recorded
        return int(info)
    return None
