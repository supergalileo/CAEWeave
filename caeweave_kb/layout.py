"""Locate displayed equations and ruled table bands using page geometry."""
from __future__ import annotations

import math
import re

from .handbook import guides

CAPTION = re.compile(r"^表\s*(\d+)\s*[-－—]\s*(\d+)")
EQUATION = re.compile(r"^[（(]\s*(\d+[-－—]\d+[a-z]?)\s*[）)]$", re.I)
CONTINUED = re.compile(r"^[（(]续[）)]$")


def bounds(points):
    xs, ys = zip(*points)
    return [int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys))]


def numbered(lines, size):
    """Right-aligned equation numbers, excluding line labels in tables."""
    w, h = size
    labels = []
    for r in lines:
        match = EQUATION.fullmatch(r["text"].strip())
        x, y, u, v = bounds(r["box"])
        if match and x > .74*w and u > .82*w:
            labels.append(((y+v)//2, x, v-y, match[1]))
    labels.sort()
    for i, (cy, x, height, label) in enumerate(labels):
        delta = max(24, min(44, round(height*.95)))
        top = max(0, cy-delta, (labels[i-1][0]+cy)//2 if i else 0)
        bottom = min(h, cy+delta, (labels[i+1][0]+cy)//2 if i+1 < len(labels) else h)
        if bottom - top > 10:
            yield label, [round(.15*w), top, x-14, bottom]


def standalone(lines, size):
    """Centred equation-like lines, excluding figure legends and prose."""
    w, h = size
    rects = [(bounds(line["box"]), line["text"].strip()) for line in lines]
    for (x, y, u, v), text in rects:
        if (abs(x+u-w) > .19*w or not .05*w < u-x < .53*w or not .08*h < y < .91*h
                or not re.search("[=≤≥∑∫]", text) or re.search("[一-龥]", text)
                or not re.search(r"[(){}∫∑≤≥∇Α-ω]", text)
                or re.search(r"(?i)subcase|config|response|load|^[ijku]\s*=|\dmm|[a-z]{4,}\s+[a-z]{3,}", text)):
            continue
        if any(abs(y+v-b-d) < 28 and (a < .23*w or c > .8*w) for (a, b, c, d), _ in rects):
            continue
        yield "", [round(.17*w), y, round(.83*w), v]


def refine(gray, box):
    """Recover the ink band nearest a label even on tilted pages."""
    import numpy as np

    x, y, u, v = box
    cy = (y+v)//2
    start = max(0, cy-85)
    mask = gray[start:cy+86, x:u] < 160
    rows = np.flatnonzero(mask.sum(axis=1) >= 3)
    bands = [g for g in np.split(rows, np.where(np.diff(rows) > 7)[0]+1) if g.size >= 5]
    if not bands:
        return box
    main = min(bands, key=lambda span: abs(start+.5*(span[0]+span[-1])-cy))
    top, bottom = max(0, start+int(main[0])-3), min(gray.shape[0], start+int(main[-1])+4)
    xs = np.flatnonzero((gray[top:bottom, x:u] < 160).sum(axis=0) >= 2)
    if len(xs) < 5:
        return box
    return [max(x, x+int(xs[0])-8), top, min(u, x+int(xs[-1])+9), bottom]


def align(pixels, lines):
    """Deskew page and text boxes in the same coordinate system."""
    import cv2
    import numpy as np

    height, width = pixels.shape
    ink = (pixels < 170).astype(np.uint8)
    long = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 44), np.uint8))
    edges = cv2.Canny(long*255, 50, 120)
    segments = cv2.HoughLinesP(edges, 1, np.pi/1800, 90, minLineLength=width*.25, maxLineGap=32)
    angles = []
    if segments is not None:
        for x, y, u, v in segments[:, 0]:
            if u-x > width*.24 and abs(v-y) < .05*(u-x):
                angles.append(math.degrees(math.atan2(float(v-y), float(u-x))))
    angle = float(np.median(angles)) if angles else 0.
    matrix = cv2.getRotationMatrix2D((width/2, height/2), angle, 1.)
    page = cv2.warpAffine(pixels, matrix, (width, height), borderValue=255)
    rects = []
    for line in lines:
        points = cv2.transform(np.float32([line["box"]]), matrix)[0]
        rects.append((bounds(points), line))
    return page, rects, angle


def rules(page):
    import cv2
    import numpy as np

    ink = (page < 180).astype(np.uint8)
    horiz = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((1, 58), np.uint8))
    horiz = cv2.morphologyEx(horiz, cv2.MORPH_CLOSE, np.ones((1, 40), np.uint8))
    contours = cv2.findContours(horiz, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
    segments = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w > page.shape[1]*.19 and 1 <= h < 18:
            segments.append((y+h//2, x, x+w))
    return sorted(segments)


def cells(page, rects, left, right, top, bottom, header):
    import numpy as np

    band = page[top+4:bottom-3, left:right] < 185
    if len(band) < 10:
        return []
    # Allow slight rule drift and breaks in scanned artwork.
    expanded = np.logical_or.reduce([band, np.roll(band, 1, axis=1), np.roll(band, -1, axis=1)])
    edge = min(8, len(band)//4)
    vertical = ((expanded.mean(axis=0) > .74) & (expanded[:edge].mean(axis=0) > .55)
                & (expanded[-edge:].mean(axis=0) > .55))
    cuts = [x+left for x in guides(vertical, 5)
            if 16 < x < right-left-16]
    if header:
        # Text strokes and shaded graphics can otherwise look like dividers.
        expected = [c["box"][2] for c in header[:-1]]
        cuts = [v for v in expected if expanded[:, v-left-5:v-left+6].any(axis=1).mean() > .50]
    if not cuts or len(cuts) > 24:
        return []
    columns = [left, *cuts, right]
    row = []
    for a, b in zip(columns, columns[1:]):
        matches = [(box, r) for box, r in rects if a <= (box[0]+box[2])/2 < b
                   and top <= (box[1]+box[3])/2 < bottom]
        crossing = any(box[0] < a-10 or box[2] > b+10 for box, _ in matches)
        uncertain = crossing or any(r["confidence"] < .8 for _, r in matches)
        value = " ".join(r["text"] for _, r in matches)
        if not value and (page[top+5:bottom-5, a+4:b-4] < 150).sum() > 30:
            uncertain = True
        row.append(dict(box=[a, top, b, bottom], value=value, warn=bool(uncertain)))
    return row


def tables(pixels, lines, previous=None):
    """Require geometric evidence below a caption, not just a mention in text."""
    page, rects, angle = align(pixels, lines)
    bars = rules(page)
    found = []
    seen = set()
    for (x, y, u, v), line in rects:
        match = CAPTION.match(line["text"])
        continuation = previous and y < 280 and CONTINUED.fullmatch(line["text"])
        if not match and not continuation:
            continue
        center = pixels.shape[1]//2 if continuation else (x+u)//2
        options = [(i, a, b) for i, (z, a, b) in enumerate(bars) if -5 <= z-v < 64
                   and abs(center-(a+b)/2) < .16*(b-a)]
        if not options:
            continue
        start, left, right = options[0]
        if start in seen:
            continue
        rows = []
        top = prev = bars[start][0]
        for z, a, b in bars[start+1:]:
            if z-prev < 20 or abs(a-left) > 36 or abs(b-right) > 36:
                continue
            if z-prev > 950:
                break
            row = cells(page, rects, left, right, prev, z, rows[0] if rows else None)
            if not row:
                break
            rows.append(row)
            prev = z
        if rows:
            seen.add(start)
            code = previous["code"] if continuation else f"{match[1]}-{match[2]}"
            title = f"表 {code}（续）" if continuation else line["text"]
            found.append(dict(code=code, title=title, continued=bool(continuation),
                              box=[left, top, right, prev], rows=rows, rotation=round(angle, 5)))
    return page, found


def embedded(page):
    """Centred equation-sized images. Skip charts, full-width artwork and inline symbols."""
    import numpy as np

    width, height = page.get_size()
    for i, obj in enumerate(page.get_objects(filter=[3])):
        x0, y0, x1, y1 = obj.get_bounds()
        w, h = x1-x0, y1-y0
        if (abs(x0+x1-width) > width*.014 or not .04*width < w < .65*width
                or h > height*.17 or h < 7):
            continue
        # Borrowed PDFium bitmap, owned by the page.
        image = np.array(obj.get_bitmap().to_pil().convert("L"))
        ink = image < 155
        if ink.mean() < .008 or ink.mean() > .36:
            continue
        yield i, [round(v, 2) for v in (x0, height-y1, x1, height-y0)], image
