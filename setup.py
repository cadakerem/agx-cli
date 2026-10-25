from setuptools import setup, find_packages
from pathlib import Path

this_dir = Path(__file__).parent
readme = (this_dir / "README.md").read_text(encoding="utf-8") if (this_dir / "README.md").exists() else ""
requirements = [
    line.strip()
    for line in (this_dir / "requirements.txt").read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.startswith("#")
]

setup(
    name="agx-cli",
    version="1.0.0",
    description="Autonomous Antigravity Terminal Agent & Multi-Cloud Hub",
    long_description=readme,
    long_description_content_type="text/markdown",
    author="CadaKerem",
    url="https://github.com/cadakerem/Sandbox",
    py_modules=[
        "cli",
        "agent",
        "router",
        "config",
        "tools",
        "tasks",
        "safety",
        "remote",
        "ui",
        "usage",
        "subagent",
        "symlinks",
        "pacer",
    ],
    install_requires=requirements,
    entry_points={
        "console_scripts": [
            "agx=cli:main",
            "agy-free=cli:main",
        ],
    },
    python_requires=">=3.10",
    classifiers=[
        "Programming Language :: Python :: 3",
        "Operating System :: OS Independent",
        "Environment :: Console",
    ],
)
