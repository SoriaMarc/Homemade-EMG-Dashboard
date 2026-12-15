# Homemade EMG: Real-Time Muscle Activity Dashboard

This repository contains a homemade EMG (electromyography) project that measures the electrical activity of my forearm muscles and shows it live on the computer. As a Biomedical Engineering student, my goal was to build a simple, low-cost biomedical device and see how a real signal from the body can be measured and processed.

I did this project after taking the **Applied Electronics** and **Instrumentation and Signal Processing** classes. I found them really interesting, mostly the hardware part, so I wanted to build something real with what I learned and see it working on my own arm.

## Demo

*Video coming soon: opening and closing my hand while the dashboard shows the muscle activity in real time.*

## Project Overview
Electrodes on my forearm are connected to an EMG sensor, and the sensor is connected to an Arduino. The Arduino reads the signal 100 times per second and sends each value to the computer through USB. A Python program receives the values, processes them and shows them on a live dashboard.

* **Sampling rate:** 100 Hz (one value every 10 ms)
* **Resolution:** 10 bits (values from 0 to 1023)
* **Connection:** USB serial at 115200 baud

## Circuit

*Circuit diagram coming soon.*

## Arduino Code
This is the code running on the Arduino. It reads the sensor on pin A0 and sends each value to the computer every 10 ms:

```cpp
void setup() {
  Serial.begin(115200); // velocitat de transferencia de 115200 (baudios=bits per segon)
}


void loop() {
  int lectura = analogRead(A0); // guarda en un valor enter la señal A0
  Serial.println(lectura);
  delay(10); // pausa el programa durant 10ms per no saturarlo, fa que vagi a 100hz
}
```

## Who Did What
The project has two parts, and the code is split in two folders so it is clear who made each part:

* **Made by me** ([`made_by_me/`](./made_by_me)): the hardware and the data acquisition. I set up the EMG sensor, the electrodes and the Arduino, wrote the Arduino code that reads the sensor, and wrote the Python code (with pyserial) that connects to the Arduino and reads each value.
* **Made by Claude** ([`made_by_claude/`](./made_by_claude)): the display part. I used Claude, an AI assistant, to build the dashboard on top of my code. This includes the signal processing, the live plots and the automatic reconnection when the USB connection drops.

## Files
* [**Arduino code**](./made_by_me/emg_arduino/emg_arduino.ino): Reads the sensor on pin A0 and sends the values to the computer. *(made by me)*
* [**Sensor reading**](./made_by_me/sensor_reading.py): Python functions that connect to the Arduino and read each value. *(made by me)*
* [**Dashboard**](./made_by_claude/dashboard.py): Window with the live plots and the activation meter. *(made by Claude)*
* [**Signal processing**](./made_by_claude/emg_core.py): Smoothing and contraction detection. *(made by Claude)*

## How the Signal is Processed
The values that come from the sensor are very noisy, so they go through a few steps before they are shown:

1. **Raw signal:** the values sent by the Arduino, from 0 to 1023.
2. **Smoothing:** the program calculates the RMS (root mean square) of the last 150 ms. This gives a smooth line that follows how strong the muscle is working.
3. **Percentage:** the smooth value is shown as a percentage (0–100%), where 100% is a strong contraction.
4. **Contraction detection:** when the activity goes above 40%, it counts as a contraction. It has to go back below 25% before the next one can be counted, so one contraction is not counted twice.

## How to Use It
1. Install the Python libraries:
   ```
   pip install -r requirements.txt
   ```
2. Upload [`emg_arduino.ino`](./made_by_me/emg_arduino/emg_arduino.ino) to the Arduino and close the Arduino Serial Monitor.
3. Run the dashboard:
   ```
   python made_by_claude/dashboard.py
   ```
4. Press **R** to start or stop a recording.

You can also try it without the sensor with `python made_by_claude/dashboard.py --fake` and hold **SPACE** to simulate a contraction.

**Safety note:** while the electrodes are on the skin, the laptop must run on battery and not be plugged into the wall.

## Author
**Marc Soria Ponseti** Biomedical Engineering (UB)
