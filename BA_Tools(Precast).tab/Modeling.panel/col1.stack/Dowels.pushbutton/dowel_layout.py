# -*- coding: utf-8 -*-
"""Dowel stations in physical distance units; independent of Revit face UV axes."""
import math


def stations(length, solid_intervals, left, right, spacing, clearance, tolerance=1e-7):
    values = (length, left, right, spacing, clearance)
    if any(math.isnan(v) or math.isinf(v) for v in values):
        raise ValueError('Dowel dimensions must be finite numbers.')
    if spacing <= 0 or min(left, right, clearance) < 0:
        raise ValueError('Spacing must be positive and offsets cannot be negative.')
    start, end = left, length-right
    if start > end+tolerance:
        raise ValueError('The two end offsets exceed the selected face length.')
    runs = []
    for low, high in solid_intervals:
        low = low+clearance if low > tolerance else low
        high = high-clearance if high < length-tolerance else high
        a, b = max(start, low), min(end, high)
        if a <= b+tolerance:
            runs.append((a, max(a,b)))
    if not runs:
        raise ValueError('No solid wall remains at this height after the end offsets and 100 mm opening clearance.')
    for anchor in (start, end):
        if not any(a-tolerance <= anchor <= b+tolerance for a,b in runs):
            raise ValueError('An end offset falls in an opening or its 100 mm clearance. Adjust the offsets or placement height.')
    result = []
    for a,b in runs:
        count = int(math.floor((b-a)/spacing))
        if count > 10000 or len(result)+count+2 > 10000:
            raise ValueError('Too many dowels. Increase the spacing (maximum 10,000 per face).')
        row = [a+i*spacing for i in range(count+1)]
        if b-row[-1] > tolerance:
            row.append(b)
        else:
            row[-1] = b
        for value in row:
            if not result or value-result[-1] > tolerance:
                result.append(value)
    return result
