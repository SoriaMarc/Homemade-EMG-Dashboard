// MADE BY ME (Marc Soria Ponseti)
// Reads the EMG sensor on pin A0 and sends each value to the computer.

void setup() {
  Serial.begin(115200); // velocitat de transferencia de 115200 (baudios=bits per segon)
}


void loop() {
  int lectura = analogRead(A0); // guarda en un valor enter la señal A0
  Serial.println(lectura);
  delay(10); // pausa el programa durant 10ms per no saturarlo, fa que vagi a 100hz
}
