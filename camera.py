"""Захват кадров с камеры и определение положения головы."""

from math import atan2, degrees, hypot
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np


def head_angles(matrix):
    """Вычисляет углы Эйлера (наклон, поворот и крен) в градусах."""
    # Берём часть матрицы, отвечающую за вращение. Знаки углов задаём от лица пользователя.
    r = np.asarray(matrix)[:3, :3]
    pitch = -degrees(atan2(r[2, 1], r[2, 2]))
    yaw = -degrees(atan2(-r[2, 0], hypot(r[0, 0], r[1, 0])))
    roll = degrees(atan2(r[1, 0], r[0, 0]))
    return pitch, yaw, roll


# Индексы точек MediaPipe: овал лица, глаза, губы и нос.
# fmt: off
CONTOURS = (
    # Овал лица
    (
        10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288,
        397, 365, 379, 378, 400, 377, 152, 148, 176, 149, 150, 136,
        172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109,
        10,
    ),
    # Левый глаз
    (33, 160, 158, 133, 153, 144, 33),
    # Правый глаз
    (362, 385, 387, 263, 373, 380, 362),
    # Губы
    (61, 40, 37, 0, 267, 270, 291, 321, 314, 17, 84, 91, 61),
    # Нос
    (168, 6, 1, 2, 98, 97, 2, 326, 327),
)
# fmt: on


class Camera:
    """Камера, локальная модель и сглаживание углов."""

    def __init__(self, index=0):
        # Открываем веб-камеру через DirectShow.
        self.cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not self.cap.isOpened():
            self.cap.release()
            raise RuntimeError("Камера недоступна")

        # Невысокое разрешение уменьшает задержку обработки кадров.
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

        # Ищем до двух лиц, чтобы отклонять кадры с несколькими людьми.
        try:
            self.detector = mp.tasks.vision.FaceLandmarker.create_from_options(
                mp.tasks.vision.FaceLandmarkerOptions(
                    base_options=mp.tasks.BaseOptions(
                        model_asset_buffer=Path(__file__)
                        .with_name("face_landmarker.task")
                        .read_bytes()
                    ),
                    running_mode=mp.tasks.vision.RunningMode.VIDEO,
                    num_faces=2,
                    output_facial_transformation_matrixes=True,
                )
            )
        except Exception:
            self.cap.release()
            raise
        self.filtered = None
        self.last_ms = -1

    def read(self, now):
        """Возвращает зеркальный кадр, углы головы и строку состояния."""
        ok, image = self.cap.read()
        if not ok:
            self.filtered = None
            return None, None, "Нет кадра"

        # MediaPipe принимает RGB и возрастающие временные метки в миллисекундах.
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
        self.last_ms = max(self.last_ms + 1, int(now * 1000))
        data = self.detector.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb), self.last_ms
        )

        # Зеркалим только превью, а не исходный кадр для нейросети.
        frame = cv2.flip(image, 1)

        # Управление разрешено, только если найдено одно лицо с матрицей поворота.
        if len(data.face_landmarks) != 1 or len(data.facial_transformation_matrixes) != 1:
            self.filtered = None
            return (
                frame,
                None,
                "Лицо не найдено" if not data.face_landmarks else "В кадре несколько лиц",
            )

        # Переводим нормализованные координаты точек в пиксели зеркального кадра.
        h, w = frame.shape[:2]
        points = np.array(
            [(round((1 - p.x) * (w - 1)), round(p.y * (h - 1))) for p in data.face_landmarks[0]],
            dtype=np.int32,
        )

        # Соединяем точки контуров, затем рисуем все точки и выделяем нос.
        for indices in CONTOURS:
            cv2.polylines(frame, [points[list(indices)]], False, (0, 215, 255), 1, cv2.LINE_AA)
        for x, y in points:
            cv2.circle(frame, (x, y), 1, (80, 235, 100), -1)
        cv2.circle(frame, tuple(points[1]), 4, (0, 100, 255), -1)
        pitch, yaw, roll = head_angles(data.facial_transformation_matrixes[0])

        # Отбрасываем недостоверные углы и слишком сильные повороты.
        if not np.isfinite([pitch, yaw, roll]).all() or abs(yaw) > 50 or abs(roll) > 25:
            self.filtered = None
            return frame, None, "Слишком большой поворот"
        angles = np.array([pitch, yaw])

        # Сглаживание: 65% текущего измерения и 35% предыдущего.
        self.filtered = angles if self.filtered is None else 0.65 * angles + 0.35 * self.filtered
        return (
            frame,
            tuple(self.filtered),
            f"Наклон {pitch:+.1f}° | Поворот {yaw:+.1f}° | Крен {roll:+.1f}°",
        )

    def close(self):
        """Освобождает камеру и ресурсы модели."""
        self.cap.release()
        self.detector.close()
