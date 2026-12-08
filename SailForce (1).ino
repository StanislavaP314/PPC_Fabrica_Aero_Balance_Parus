#include <Servo.h>
#include <HX711.h>
#include <math.h>

Servo mast;
HX711 sensor[4];

// Каналы в порядке X+, X-, Y+, Y-.
const byte dt[] = {5, 8, 11, A1};
const byte sck[] = {6, 9, 12, A0};
const char* const channel[] = {"X+", "X-", "Y+", "Y-"};
const float k[] = {1923.5, 1824.2, 1827.7, 1299.9};
const float calibrationZero[] = {130690, 1300, 1810, 159190};

const byte servoPin = 3;
const byte homeAngle = 90;
const byte lastAngle = 120;
const byte angleStep = 2;
const byte angleCount = (lastAngle - homeAngle) / angleStep + 1;
const bool detachDuringMeasurement = true;

float background[angleCount][4];
bool backgroundReady = false;

void setAngle(byte angle) {
  if (!mast.attached()) mast.attach(servoPin);
  mast.write(angle);
}

void parkMast() {
  setAngle(homeAngle);  // В ожидании оставляем удержание включённым.
  delay(500);
  Serial.println(F("Idle at 90 deg. Send b (wind OFF) or w (wind ON)."));
}

bool readFour(long raw[]) {
  for (byte i = 0; i < 4; i++) {
    if (!sensor[i].wait_ready_timeout(500)) {
      Serial.print(F("No data from "));
      Serial.println(channel[i]);
      return false;
    }
    raw[i] = sensor[i].read();
  }
  return true;
}

bool measureAngle(byte angle, float mean[]) {
  setAngle(angle);
  delay(500);
  if (detachDuringMeasurement) {
    mast.detach();
    digitalWrite(servoPin, LOW);
  }
  delay(1500);

  long raw[4];
  if (!readFour(raw)) return false;  // Пропускаем старые отсчёты.

  int64_t sum[4] = {};
  unsigned int count = 0;
  unsigned long start = millis();
  do {
    if (!readFour(raw)) return false;
    for (byte i = 0; i < 4; i++) sum[i] += raw[i];
    count++;
  } while (millis() - start < 10000UL);

  for (byte i = 0; i < 4; i++) mean[i] = (float)sum[i] / count;
  return true;
}

void printForce(byte angle, const float mean[], const float zero[]) {
  float force[4];
  for (byte i = 0; i < 4; i++) {
    force[i] = (mean[i] - zero[i]) / k[i] * 0.00981f;
  }

  float fx = force[0] - force[1];
  float fy = force[2] - force[3];
  Serial.print(angle);
  Serial.print(',');
  Serial.print(fx, 4);
  Serial.print(',');
  Serial.print(fy, 4);
  Serial.print(',');
  Serial.println(sqrt(fx * fx + fy * fy), 4);
}

void recordBackground() {
  // Заменяем предыдущий фон только после полного успешного прохода.
  float nextBackground[angleCount][4];
  for (byte a = 0; a < angleCount; a++) {
    byte angle = homeAngle + a * angleStep;
    if (!measureAngle(angle, nextBackground[a])) return;
    Serial.print(F("Background OK at "));
    Serial.println(angle);
  }
  memcpy(background, nextBackground, sizeof(background));
  backgroundReady = true;
  Serial.println(F("Background ready."));
}

void measureWind() {
  if (backgroundReady) Serial.println(F("Zero: measured background per angle"));
  else Serial.println(F("Zero: calibration constants"));

  Serial.println(F("angle_deg,Fx_N,Fy_N,Ftotal_N"));
  for (byte a = 0; a < angleCount; a++) {
    byte angle = homeAngle + a * angleStep;
    float mean[4];
    if (!measureAngle(angle, mean)) return;
    const float* zero = backgroundReady ? background[a] : calibrationZero;
    printForce(angle, mean, zero);
  }
  Serial.println(F("Done."));
}

void setup() {
  Serial.begin(115200);
  for (byte i = 0; i < 4; i++) sensor[i].begin(dt[i], sck[i]);
  parkMast();
}

void loop() {
  if (!Serial.available()) return;
  char command = Serial.read();
  if (command == 'b') recordBackground();
  else if (command == 'w') measureWind();
  else return;

  parkMast();  // Возврат на 90° и при успехе, и при ошибке HX711.
}
