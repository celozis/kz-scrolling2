"""Распознавание жестов по углам головы: pitch вверх, yaw вправо."""

from dataclasses import dataclass
from math import isfinite


@dataclass
class Thresholds:
    """Углы срабатывания жестов по умолчанию, в градусах."""

    next_angle: float = 17
    previous_angle: float = 17
    like_angle: float = 17
    comments_angle: float = 17
    scroll_angle: float = 4.5


@dataclass
class Result:
    """Результат обработки одного кадра."""

    action: str | None = None
    speed: float = 0.0  # От -1 (вверх) до +1 (вниз).
    stage: str = "ready"
    pitch: float = 0
    yaw: float = 0
    candidate: str | None = None
    angle: float = 0
    threshold: float = 0
    progress: float = 0


class Gestures:
    """Общая логика для калибровки и управления YouTube."""

    def __init__(self, thresholds=None):
        self.thresholds = thresholds or Thresholds()
        self.neutral = None
        self.last_time = None
        self.mode = None
        self.interrupt()

    def interrupt(self):
        """Сбрасывает состояние жеста, но сохраняет нейтральную позу."""
        self.calibration = None
        self.armed = False
        self.tilt_armed = False
        self.direction = 0

    def reset_neutral(self):
        """Сбрасывает нейтраль для повторной калибровки."""
        self.neutral = None
        self.interrupt()

    def set_thresholds(self, thresholds):
        """Применяет новые пороги без ложного срабатывания жеста."""
        if thresholds != self.thresholds:
            self.thresholds = thresholds
            self.interrupt()

    def observe(self, pose, mode, now):
        """Анализирует очередную позу и определяет действие или скорость прокрутки."""
        # При смене экрана или паузе между кадрами больше 350 мс сбрасываем жест.
        if mode != self.mode or (self.last_time is not None and now - self.last_time > 0.35):
            self.interrupt()
        self.mode, self.last_time = mode, now

        # Без корректной позы или подходящего экрана ничего не выполняем.
        if mode not in ("feed", "comments") or pose is None or not all(map(isfinite, pose)):
            self.interrupt()
            return Result(stage="no_screen" if mode == "other" else "no_face")

        pitch, yaw = pose

        # Калибровка: голова должна оставаться почти неподвижной одну секунду.
        # pmin/pmax — диапазон наклона, ymin/ymax — диапазон поворота.
        if self.neutral is None:
            start, pmin, pmax, ymin, ymax = self.calibration or (now, pitch, pitch, yaw, yaw)
            pmin, pmax = min(pmin, pitch), max(pmax, pitch)
            ymin, ymax = min(ymin, yaw), max(ymax, yaw)
            # Если разброс углов больше 6°, начинаем отсчёт заново.
            if max(pmax - pmin, ymax - ymin) > 6:
                start, pmin, pmax, ymin, ymax = now, pitch, pitch, yaw, yaw
            self.calibration = start, pmin, pmax, ymin, ymax
            progress = min(1.0, now - start)
            if progress < 1:
                return Result(stage="calibrating", progress=progress)
            self.neutral = ((pmin + pmax) / 2, (ymin + ymax) / 2)
            self.armed = True
            return Result()

        # Считаем отклонение от личной нейтрали, а не от абсолютного нуля модели.
        pitch, yaw = pitch - self.neutral[0], yaw - self.neutral[1]
        vertical, lateral = abs(pitch), abs(yaw)
        movement = max(vertical, lateral)
        result = Result(pitch=pitch, yaw=yaw)
        t = self.thresholds

        # Возврат в нейтраль разрешает следующий разовый жест.
        if movement <= 6:
            self.armed = True

        # В комментариях наклон управляет скоростью, а поворот вправо закрывает панель.
        if mode == "comments":
            if vertical <= 3 and lateral <= 6:
                self.tilt_armed = True
            direction = 1 if pitch < 0 else -1
            # Разные пороги старта и остановки подавляют дрожание у границы.
            if (
                self.tilt_armed
                and vertical > lateral
                and lateral < t.comments_angle
                and vertical > 3
                and (self.direction == direction or vertical >= t.scroll_angle)
            ):
                self.direction = direction
                # Скорость растёт пропорционально наклону и ограничена единицей.
                result.speed = direction * min(1.0, (vertical - 3) / 16)
                result.stage = "scroll"
                return result
            self.direction = 0
            action = "close_comments" if yaw > 0 and lateral > vertical else None
            threshold = t.comments_angle

        # В ленте выбираем более сильное движение: вертикальное или горизонтальное.
        elif vertical >= lateral:
            action, threshold = (
                ("next", t.next_angle) if pitch > 0 else ("previous", t.previous_angle)
            )
        else:
            action, threshold = (
                ("open_comments", t.comments_angle) if yaw > 0 else ("like", t.like_angle)
            )

        # Показываем кандидата в калибровке даже до фактического срабатывания.
        if action and movement > 6:
            result.candidate, result.angle, result.threshold = action, movement, threshold
        if not self.armed:
            result.stage = "recenter"

        # После команды блокируем повтор, пока пользователь не вернётся в нейтраль.
        elif movement >= threshold:
            self.armed = False
            if action:
                result.action, result.stage = action, "trigger"
                if action == "close_comments":
                    self.tilt_armed = False
            else:
                result.stage = "ignored"
        return result
