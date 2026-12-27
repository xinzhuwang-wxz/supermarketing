"""Interpreter admission shared by the source installer and SuperMarketing doctor."""

# Keep this bootstrap module free of installed dependencies. The locked NumPy,
# NetworkX and rembg distributions determine the lower, excluded and upper versions.
REQUIRES_PYTHON = ">=3.12,!=3.14.1,<4"
PYTHON_LABEL = "Python >= 3.12, < 4 (except 3.14.1)"


def supported(version) -> bool:
    release = tuple(version[:3])
    return (3, 12) <= release < (4,) and release != (3, 14, 1)


def repair_hint(version) -> str:
    detected = ".".join(map(str, version[:3]))
    return (
        f"SuperMarketing locked dependencies require {PYTHON_LABEL}. Detected Python {detected}. "
        "Use Python 3.12 and run PYTHON=python3.12 ./setup.sh --check from the repository root. "
        "On Windows, select Python 3.12 on PATH and run ./setup.ps1 -Check."
    )
