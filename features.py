"""Image measurements shared by the terrain builder and live locator."""
import cv2 as cv
import numpy as np


def light(frame):
    return cv.cvtColor(frame, cv.COLOR_BGRA2GRAY if frame.shape[2] == 4 else cv.COLOR_BGR2GRAY)


def small(frame, wh):
    return cv.resize(frame, wh, interpolation=cv.INTER_AREA if frame.shape[1] > wh[0] else cv.INTER_LINEAR)


def detail(gray):
    # Band-pass and local contrast normalization, robust to the translucent HUD.
    f = gray.astype(np.float32)
    band = cv.GaussianBlur(f, (5, 5), .66) - cv.GaussianBlur(f, (13, 13), 2.35)
    rms = cv.sqrt(cv.boxFilter(band*band, -1, (9, 9)) + 14.)
    return np.clip(np.rint(band * 14. / rms), -27, 27).astype(np.int8)


def map_contrast(gray):
    return cv.createCLAHE(clipLimit=2.0, tileGridSize=(max(2, gray.shape[1]//48),
                                                     max(2, gray.shape[0]//48))).apply(gray)


def marker_planes(bgr):
    hsv = cv.cvtColor(bgr, cv.COLOR_BGR2HSV)
    orange = cv.inRange(hsv, (13, 77, 232), (30, 255, 255))
    white = cv.inRange(hsv, (0, 0, 218), (179, 63, 255))
    brown = cv.inRange(hsv, (6, 92, 68), (24, 255, 221))
    return orange, white, brown


def heading_stamp(bgr):
    # Game map title is white with a dark edge. Use luminance gradients so that
    # bright cloud banks and dark areas both allow recognition.
    gray = light(bgr)
    base = cv.GaussianBlur(gray, (7, 7), 1.4)
    return cv.subtract(gray, base)
