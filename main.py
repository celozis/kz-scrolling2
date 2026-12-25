"""Интерфейс Tkinter: калибровка и управление YouTube."""

import json
import time
import tkinter as tk
from dataclasses import asdict
from pathlib import Path
from tkinter import ttk

import cv2
from PIL import Image, ImageTk

from camera import Camera
from gestures import Gestures, Thresholds
from youtube import YouTube

ROOT = Path(__file__).parent
SETTINGS = ROOT / "settings.json"
# Человекочитаемые подписи внутренних команд.
ACTIONS = {
    "next": "Следующий ролик",
    "previous": "Предыдущий ролик",
    "like": "Лайк",
    "open_comments": "Открыть комментарии",
    "close_comments": "Закрыть комментарии",
}
# Параметры ползунков: имя поля, подпись, минимум, максимум и шаг.
FIELDS = (
    ("next_angle", "Следующий ролик", 8, 35, 1),
    ("previous_angle", "Предыдущий ролик", 8, 35, 1),
    ("like_angle", "Лайк", 8, 35, 1),
    ("comments_angle", "Открыть / закрыть комментарии", 8, 35, 1),
    ("scroll_angle", "Начало прокрутки комментариев", 3.5, 14, 0.5),
)
STAGES = {
    "ready": "Готово",
    "recenter": "Верните голову в нейтраль",
    "no_face": "Нет подходящего лица",
    "no_screen": "Ожидаем Shorts",
    "ignored": "Жест не действует в этом режиме",
}


def load_thresholds():
    """Загружает сохранённые пороги или значения по умолчанию."""
    try:
        values = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return Thresholds(
            **{key: min(hi, max(lo, float(values[key]))) for key, _, lo, hi, _ in FIELDS}
        )
    except (OSError, ValueError, TypeError, KeyError):
        return Thresholds()


class App:
    """Связывает камеру, распознавание жестов, окно и браузер."""

    def __init__(self, root):
        self.root, self.camera = root, None
        self.gestures = Gestures(load_thresholds())
        self.browser, self.live = YouTube(), False
        root.title("Shorts без рук — Python")
        root.protocol("WM_DELETE_WINDOW", self.close)

        # Основная область: слева изображение камеры, справа настройки.
        panel = ttk.Frame(root, padding=12)
        panel.pack(fill="both", expand=True)
        self.preview = tk.Label(
            panel, background="#15171b", foreground="white", text="Нажмите «Калибровка»"
        )
        self.preview.grid(row=0, column=0, sticky="nsew")
        side = ttk.Frame(panel, padding=(14, 0, 0, 0))
        side.grid(row=0, column=1, sticky="ns")
        ttk.Label(side, text="Калибровка", font=("Segoe UI", 16, "bold")).pack(anchor="w")

        # В режиме калибровки имитируем один из двух экранов YouTube.
        self.mode = tk.StringVar(value="feed")
        for value, label in (("feed", "Лента Shorts"), ("comments", "Комментарии")):
            ttk.Radiobutton(
                side, text=label, variable=self.mode, value=value, command=self.gestures.interrupt
            ).pack(anchor="w")

        # Создаём ползунки чувствительности из общей таблицы FIELDS.
        self.scales = {}
        for key, label, lo, hi, step in FIELDS:
            ttk.Label(side, text=label).pack(anchor="w", pady=(5, 0))
            scale = tk.Scale(
                side,
                from_=lo,
                to=hi,
                resolution=step,
                orient="horizontal",
                length=240,
                highlightthickness=0,
            )
            scale.set(getattr(self.gestures.thresholds, key))
            scale.pack(anchor="w")
            self.scales[key] = scale

        # Каждая кнопка вызывает соответствующий метод приложения.
        for label, fn in (
            ("Калибровка", self.start),
            ("Начать YouTube", self.start_live),
            ("Заново снять нейтраль", self.gestures.reset_neutral),
            ("Сохранить пороги", self.save),
            ("По умолчанию", self.defaults),
            ("Остановить камеру", self.stop),
        ):
            ttk.Button(side, text=label, command=fn).pack(fill="x", pady=(5, 0))

        # Строки диагностики обновляются после обработки кадров.
        self.angles = tk.StringVar(value="Углы: —")
        self.status = tk.StringVar(value="Камера выключена")
        self.last = tk.StringVar(value="Последний жест: —")
        self.browser_status = tk.StringVar(value="Режим: калибровка")
        for value in (self.angles, self.status, self.last, self.browser_status):
            ttk.Label(panel, textvariable=value, font=("Segoe UI", 11)).grid(
                row=(self.angles, self.status, self.last, self.browser_status).index(value) + 1,
                column=0,
                columnspan=2,
                sticky="w",
                pady=3,
            )
        self.preview.configure(width=76, height=28)

        # Tkinter вызывает обработчик периодически, без отдельного цикла интерфейса.
        root.after(30, self.tick)

    def start(self):
        """Запускает калибровку без действий в браузере."""
        self.live = False
        self.browser.pause()
        self.gestures.interrupt()
        self.open_camera()

    def start_live(self):
        """Включает управление YouTube с текущими порогами."""
        self.open_camera()
        if self.camera:
            self.live = True
            self.gestures.interrupt()
            self.browser.start()

    def open_camera(self):
        """Открывает камеру, если она ещё не запущена."""
        if self.camera is None:
            try:
                self.camera = Camera()
                self.gestures.reset_neutral()
            except Exception as exc:
                self.status.set(f"Ошибка запуска: {exc}")

    def thresholds(self):
        """Собирает текущие значения ползунков."""
        return Thresholds(**{key: scale.get() for key, scale in self.scales.items()})

    def save(self):
        """Сохраняет только числовые настройки в JSON."""
        SETTINGS.write_text(json.dumps(asdict(self.thresholds()), indent=2), encoding="utf-8")
        self.last.set("Пороги сохранены")

    def defaults(self):
        """Устанавливает исходные значения порогов."""
        for key, scale in self.scales.items():
            scale.set(getattr(Thresholds(), key))

    def stop(self):
        """Останавливает управление и освобождает камеру."""
        self.live = False
        self.browser.pause()
        if self.camera:
            self.camera.close()
            self.camera = None
        self.gestures.interrupt()
        self.preview.configure(image="", text="Камера выключена", width=76, height=28)
        self.preview.image = None
        self.status.set("Камера выключена")
        self.angles.set("Углы: —")

    def tick(self):
        """Обрабатывает кадр, обновляет диагностику и передаёт распознанный жест."""
        self.browser_status.set(
            (
                self.browser.status
                + (" | " + self.browser.feedback if self.browser.feedback else "")
            )
            if self.live
            else "Режим: калибровка"
        )
        if self.camera:
            try:
                # Получаем углы головы и применяем текущие настройки.
                frame, pose, raw = self.camera.read(time.monotonic())
                self.gestures.set_thresholds(self.thresholds())
                # В рабочем режиме экран определяет браузер; устаревшие данные игнорируем.
                state = self.browser.state
                mode = (
                    (state[0] if time.monotonic() - state[2] <= 0.35 else "other")
                    if self.live
                    else self.mode.get()
                )
                result = self.gestures.observe(pose, mode, time.monotonic())
                # Только рабочий режим отправляет команды; без лица отменяем ожидающий жест.
                if self.live:
                    if pose is None:
                        self.browser.cancel_pending()
                    self.browser.send(result, state)
                # Показываем обработанный кадр в Tkinter.
                if frame is not None:
                    pic = ImageTk.PhotoImage(
                        Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                    )
                    self.preview.configure(image=pic, width=frame.shape[1], height=frame.shape[0])
                    self.preview.image = pic
                self.angles.set(
                    raw
                    + (
                        f" | От нейтрали: {result.pitch:+.1f}° / {result.yaw:+.1f}°"
                        if pose is not None and self.gestures.neutral
                        else ""
                    )
                )
                # Объясняем пользователю, что происходит с текущим жестом.
                if result.stage == "calibrating":
                    self.status.set(f"Смотрите прямо: {result.progress:.0%}")
                elif result.action:
                    label = "Жест" if self.live else "Сработал бы жест"
                    self.last.set(f"{label}: {ACTIONS[result.action]} ({result.angle:.1f}°)")
                    self.status.set("Распознан жест — вернитесь к нейтрали")
                elif result.speed:
                    self.status.set(
                        f"Прокрутка: {'вниз' if result.speed > 0 else 'вверх'} {abs(result.speed):.0%}"
                    )
                elif result.candidate and result.stage == "ready":
                    self.status.set(
                        f"{ACTIONS[result.candidate]}: {result.angle:.1f}° / {result.threshold:.1f}°"
                    )
                else:
                    self.status.set(STAGES.get(result.stage, result.stage))
            except Exception as exc:
                self.stop()
                self.status.set(f"Ошибка камеры: {exc}")

        # Назначаем следующий вызов через 25 мс после завершения текущего.
        self.root.after(25, self.tick)

    def close(self):
        """Закрывает окно, камеру и собственный браузерный профиль."""
        self.stop()
        self.browser.close()
        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
