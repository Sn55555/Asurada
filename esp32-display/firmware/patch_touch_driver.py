"""Preserve CST92xx I2C error detection with the pinned SensorLib package."""

from pathlib import Path

Import("env")


def patch(path, replacements):
    source = path.read_text(encoding="utf-8")
    updated = source
    for old, new in replacements:
        if new in updated:
            continue
        if updated.count(old) != 1:
            raise RuntimeError(f"SensorLib touch patch does not match {path}")
        updated = updated.replace(old, new, 1)
    if updated != source:
        path.write_text(updated, encoding="utf-8")


driver = Path(env.subst("$PROJECT_LIBDEPS_DIR/$PIOENV/SensorLib/src/touch"))

patch(driver / "TouchDrvCST92xx.h", [
    (
        "    bool isPressed();",
        "    bool lastPointReadSucceeded() const { return _last_point_read_succeeded; }\n\n"
        "    bool isPressed();",
    ),
    (
        "    int16_t _center_btn_y;",
        "    int16_t _center_btn_y;\n    bool _last_point_read_succeeded = false;",
    ),
])

patch(driver / "TouchDrvCST92xx.cpp", [
    (
        "    if (!x_array || !y_array || !get_point) {",
        "    _last_point_read_succeeded = false;\n    if (!x_array || !y_array || !get_point) {",
    ),
    (
        '        log_e("Write read ack error");\n        return 0;\n    }',
        '        log_e("Write read ack error");\n        return 0;\n    }\n'
        "    _last_point_read_succeeded = true;",
    ),
])
