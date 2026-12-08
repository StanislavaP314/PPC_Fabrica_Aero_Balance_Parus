"""
Логгер для аэродинамических весов.

Команды (вводишь в консоль и жмёшь Enter):
    c - проход «фон» (без ветра)
    w - проход «с ветром» (трубу включаешь и ждёшь установления потока сама)
    s - остановить текущий проход
    q - выход

Каждый проход сохраняется в новый файл data/<c|w>_<дата>_<время>.csv
Столбцы: t_ms, angle, dir, x_plus, x_minus, y_plus, y_minus
    t_ms  - миллисекунды от начала прохода (по часам Arduino)
    angle - заданный угол сервопривода, градусы
    dir   - 1 при увеличении угла, -1 при уменьшении
    остальное - сырые значения HX711 (без вычитания фона и без калибровки)

Нужен pyserial:  pip install pyserial
Serial Monitor в Arduino IDE при этом должен быть закрыт (порт занят одной программой).
"""

import csv
import datetime as dt
import os
import threading
import time

import serial
from serial.tools import list_ports

PORT = "COM3"          # поменяй на свой порт (Linux/Mac: "/dev/ttyUSB0", "/dev/ttyACM0", ...)
BAUD = 115200
OUT_DIR = "data"

HEADER = ["t_ms", "angle", "dir", "x_plus", "x_minus", "y_plus", "y_minus"]
MODE_NAME = {"c": "ФОН  ", "w": "ВЕТЕР"}


class Run:
    """Состояние текущего прохода."""

    def __init__(self):
        self.active = False
        self.mode = "c"
        self.path = ""
        self.file = None
        self.writer = None
        self.key = None            # (угол, направление) текущей точки
        self.sum = [0] * 4         # суммы для среднего по текущему углу
        self.n = 0
        self.last_live = 0.0


run = Run()


def fmt(angle, direction, v):
    arrow = "↑" if direction > 0 else "↓"
    return (f"{MODE_NAME[run.mode]} | угол {angle:3d}° {arrow} | "
            f"X+ {v[0]:10.0f} | X- {v[1]:10.0f} | Y+ {v[2]:10.0f} | Y- {v[3]:10.0f}")


def flush_point():
    """Печатает итоговую строку (средние) для только что законченного угла."""
    if run.n and run.key:
        angle, direction = run.key
        mean = [s / run.n for s in run.sum]
        print("\r" + fmt(angle, direction, mean) + f"   (среднее по {run.n} отсч.)")
        run.file.flush()


def start_run(mode):
    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    run.path = os.path.join(OUT_DIR, f"{mode}_{stamp}.csv")
    run.file = open(run.path, "w", newline="", encoding="utf-8")
    run.writer = csv.writer(run.file)
    run.writer.writerow(HEADER)
    run.mode = mode
    run.key = None
    run.sum = [0] * 4
    run.n = 0
    run.last_live = 0.0
    run.active = True


def finish_run(status):
    flush_point()
    run.file.close()
    path = run.path
    if status == "STOPPED":
        new_path = path[:-4] + "_stopped.csv"
        os.replace(path, new_path)
        path = new_path
    run.active = False
    print(f"[{'готово' if status == 'END' else 'остановлено'}] файл: {os.path.abspath(path)}")


def handle_data(line):
    parts = line.split(",")
    if len(parts) != 8 or not run.active:
        return
    try:
        angle, direction, t_ms = int(parts[1]), int(parts[2]), int(parts[3])
        v = [int(x) for x in parts[4:8]]
    except ValueError:
        return  # битая строка - пропускаем

    run.writer.writerow([t_ms, angle, direction, *v])

    key = (angle, direction)
    if key != run.key:
        flush_point()
        run.key = key
        run.sum = [0] * 4
        run.n = 0
    for i in range(4):
        run.sum[i] += v[i]
    run.n += 1

    now = time.time()
    if now - run.last_live > 0.4:      # «живая» строка, обновляется ~2 раза в секунду
        print("\r" + fmt(angle, direction, v), end="", flush=True)
        run.last_live = now


def reader(ser, stop):
    while not stop.is_set():
        try:
            raw = ser.readline()
        except serial.SerialException:
            print("\n[!] потеряна связь с Arduino")
            break
        if not raw:
            continue
        line = raw.decode("utf-8", errors="ignore").strip()
        if not line:
            continue
        if line.startswith("D,"):
            handle_data(line)
        elif line in ("END", "STOPPED"):
            if run.active:
                finish_run(line)
        elif line.startswith("START"):
            print(f"[старт прохода, режим {line.split(',')[-1]}]")
        else:
            print("\r[Arduino] " + line.lstrip("# "))


def main():
    try:
        ser = serial.Serial(PORT, BAUD, timeout=0.5)
    except serial.SerialException as e:
        ports = ", ".join(p.device for p in list_ports.comports()) or "не найдено"
        print(f"Не удалось открыть {PORT}: {e}")
        print(f"Доступные порты: {ports}")
        return

    time.sleep(2.0)             # Nano перезагружается при открытии порта
    ser.reset_input_buffer()

    stop = threading.Event()
    threading.Thread(target=reader, args=(ser, stop), daemon=True).start()

    print("Команды: c - фон, w - с ветром, s - стоп, q - выход")
    try:
        while True:
            cmd = input().strip().lower()
            if cmd in ("c", "w"):
                if run.active:
                    print("Проход уже идёт. Остановить: s")
                    continue
                start_run(cmd)
                ser.write(cmd.encode())
            elif cmd == "s":
                ser.write(b"s")
            elif cmd == "q":
                if run.active:
                    print("Сначала останови проход (s)")
                    continue
                break
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        if run.active:
            ser.write(b"s")
            time.sleep(1.0)
        stop.set()
        ser.close()


if __name__ == "__main__":
    main()
