#include <Servo.h>
#include <HX711.h>

// ---------- Пины ----------
const uint8_t PIN_SERVO = 3;
// порядок каналов везде одинаковый: X+, X-, Y+, Y-
const uint8_t PIN_DT[4]  = {5, 8, 11, A1};
const uint8_t PIN_SCK[4] = {6, 9, 12, A0};

// ---------- Параметры прохода ----------
const int ANGLE_HOME = 90;              // начальное положение паруса
const int ANGLE_MIN  = 35;
const int ANGLE_MAX  = 90;
const int ANGLE_STEP = 2;
const unsigned long SETTLE_MS = 1000;   // ждём после поворота сервопривода
const unsigned long RECORD_MS = 5000;  // время записи на каждом угле
const unsigned long HOME_MS   = 1000;   // время на возврат в положение 90°

// true  - после каждого поворота сигнал на сервопривод отключается (он не дёргается),
// false - сервопривод всё время удерживает угол (как в прошлой версии)
const bool DETACH_SERVO = true;

Servo servo;
HX711 cell[4];

// true, если пришла команда остановки
bool stopRequested() {
  while (Serial.available()) {
    char ch = Serial.read();
    if (ch == 's' || ch == 'S') return true;
  }
  return false;
}

// true, если у всех четырёх модулей готов новый отсчёт
bool allReady() {
  for (uint8_t i = 0; i < 4; i++) {
    if (!cell[i].is_ready()) return false;
  }
  return true;
}

// пауза с проверкой команды остановки; false, если остановили
bool pauseMs(unsigned long ms) {
  unsigned long t = millis();
  while (millis() - t < ms) {
    if (stopRequested()) return false;
  }
  return true;
}


bool moveServo(int angle, unsigned long moveTime) {
  servo.attach(PIN_SERVO);   // 1. Включаем подачу сигнала
  servo.write(angle);        // 2. Задаём целевой угол
  bool ok = pauseMs(moveTime);  // 3. Ждём, пока вал дойдёт до точки
  if (DETACH_SERVO) {
    servo.detach();          // 4. Отключаем сигнал
  }
  return ok;
}

// поворот на угол, ожидание и запись; false, если остановили
bool measureAngle(int angle, int dir, unsigned long t0) {
  if (!moveServo(angle, SETTLE_MS)) return false;

  // выбрасываем один отсчёт, который мог «залежаться» с момента поворота
  while (!allReady()) {
    if (stopRequested()) return false;
  }
  for (uint8_t i = 0; i < 4; i++) cell[i].read();

  unsigned long tStart = millis();
  while (millis() - tStart < RECORD_MS) {
    if (stopRequested()) return false;
    if (!allReady()) continue;

    unsigned long t = millis() - t0;
    long v[4];
    for (uint8_t i = 0; i < 4; i++) v[i] = cell[i].read();

    Serial.print(F("D,"));
    Serial.print(angle);
    Serial.print(',');
    Serial.print(dir);
    Serial.print(',');
    Serial.print(t);
    for (uint8_t i = 0; i < 4; i++) {
      Serial.print(',');
      Serial.print(v[i]);
    }
    Serial.println();
  }
  return true;
}

void runSweep(char mode) {
  Serial.print(F("START,"));
  Serial.println(mode);

  unsigned long t0 = millis();
  bool ok = true;

  for (int a = ANGLE_MAX - ANGLE_STEP; ok && a >= ANGLE_MIN; a -= ANGLE_STEP) {
    ok = measureAngle(a, -1, t0);
  }

  for (int a = ANGLE_MIN; ok && a <= ANGLE_MAX; a += ANGLE_STEP) {
    ok = measureAngle(a, +1, t0);
  }
  
  

  moveServo(ANGLE_HOME, HOME_MS);  // парус возвращается на 90° и остаётся там
  Serial.println(ok ? F("END") : F("STOPPED"));
}

void setup() {
  Serial.begin(115200);
  for (uint8_t i = 0; i < 4; i++) {
    cell[i].begin(PIN_DT[i], PIN_SCK[i]);  // канал A, усиление 128
  }
  moveServo(ANGLE_HOME, HOME_MS);
  Serial.println(F("# READY: c = background, w = wind, s = stop"));
}

void loop() {
  if (!Serial.available()) return;
  char ch = Serial.read();
  if (ch == 'c' || ch == 'w') {
    runSweep(ch);
  }
}