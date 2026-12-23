"""Proves that the sources and the images of the open edition hold no paid module.

``python scripts/release/check_open_edition.py [<service>=<image>...]``

The sources may not name the paid package, except in this script. An image may hold only the Python files that Git tracks
here, and only packages of the public index or of ``libs``. Needs Python 3.11 and, for images, Docker.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAID_PACKAGE = "ai_interview_enterprise"
PAID_NAMES = (PAID_PACKAGE, PAID_PACKAGE.replace("_", "-"), "AI-Interview-Tutor-Enterprise")
# Where the Dockerfile of a service puts the directories of this repository.
SERVICES = {
    "platform-core": {
        "app/src": "apps/platform-core/src",
        "app/migrations": "apps/platform-core/migrations",
        "app/notification/migrations": "workers/notification/migrations",
    },
    "interview-service": {
        "app/src": "apps/interview-runtime/src",
        "app/migrations": "apps/interview-runtime/migrations",
    },
    "analyze-service": {"app/src": "workers/cv-analysis/src"},
    "ai-processing-service": {"app/src": "workers/ai-processing/src"},
    "notification-service": {"app/src": "workers/notification/src"},
}

# Runs inside the image with the Python of the application.
INSPECT = """
import hashlib, importlib.metadata, json, os, sys

files = {}
for top in ("/app", "/libs"):
    for directory, _, names in os.walk(top):
        for name in names:
            if name.endswith((".py", ".so", ".pyc")):
                path = os.path.join(directory, name)
                with open(path, "rb") as file:
                    files[path[1:]] = hashlib.sha256(file.read().replace(b"\\r\\n", b"\\n")).hexdigest()

packages = {}
for item in importlib.metadata.distributions():
    source = item.read_text("direct_url.json")
    packages[item.metadata["Name"]] = json.loads(source)["url"] if source else None

paid = sys.argv[1]
found = []
for directory, folders, names in os.walk("/"):
    if directory == "/":
        folders[:] = [name for name in folders if name not in ("proc", "sys", "dev")]
    found += [os.path.join(directory, name) for name in (*folders, *names) if paid in name.replace("-", "_").lower()]
print(json.dumps({"files": files, "packages": packages, "found": found, "extensions": os.environ.get("EXTENSIONS")}))
"""


def git(*arguments: str) -> bytes:
    return subprocess.run(["git", *arguments], cwd=ROOT, check=True, capture_output=True).stdout


def tracked_files(*directories: str) -> dict[str, str]:
    """Return the hash of every tracked file. The end of a line depends on the settings of Git, so it is not compared."""
    names = git("ls-files", "-z", "--", *directories).decode().split("\0")
    return {
        name: hashlib.sha256((ROOT / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
        for name in names
        if name and (ROOT / name).is_file()
    }


def check_sources() -> list[str]:
    own_name = Path(__file__).relative_to(ROOT).as_posix()
    problems = []
    for name in git("ls-files", "-z").decode().split("\0"):
        # The documents describe the paid edition by its name, but no document gets into an image.
        if not name or name == own_name or name.endswith(".md") or not (ROOT / name).is_file():
            continue
        content = (ROOT / name).read_bytes().lower()
        problems += [f"{name} names {word}" for word in PAID_NAMES if word.lower().encode() in content]
    return problems


def check_image(service: str, image: str) -> list[str]:
    command = ["docker", "run", "--rm", "--interactive", "--network", "none", "--entrypoint", "python", image]
    result = subprocess.run([*command, "-", PAID_PACKAGE], input=INSPECT.encode(), capture_output=True)
    if result.returncode:
        return [f"{image} cannot be inspected: {result.stderr.decode(errors='replace').strip()[-300:]}"]
    image_content = json.loads(result.stdout)

    problems = [f"{path} belongs to the paid package" for path in image_content["found"]]
    if image_content["extensions"] is not None:
        problems.append("EXTENSIONS is set in the image")
    for name, url in image_content["packages"].items():
        if url is not None and not url.startswith("file:///libs/"):
            problems.append(f"the package {name} does not come from the public index or from libs")

    expected = {}
    for target, source in SERVICES[service].items():
        expected |= {
            target + name.removeprefix(source): digest
            for name, digest in tracked_files(source).items()
            if name.endswith(".py")
        }
    libraries = {name: digest for name, digest in tracked_files("libs").items() if name.endswith(".py")}
    actual = image_content["files"]
    for path, digest in actual.items():
        if (expected | libraries).get(path) != digest:
            problems.append(f"{path} is not the file of this commit")
    problems += [f"{path} is missing" for path in expected if path not in actual]
    return [f"{image}: {problem}" for problem in problems]


def main(arguments: list[str]) -> int:
    problems = check_sources()
    for argument in arguments:
        service, _, image = argument.partition("=")
        if service not in SERVICES or not image:
            print(f"Expected <service>=<image> with one of {', '.join(SERVICES)}, got {argument}", file=sys.stderr)
            return 2
        problems += check_image(service, image)
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print(f"No paid module in the sources and in {len(arguments)} images")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
