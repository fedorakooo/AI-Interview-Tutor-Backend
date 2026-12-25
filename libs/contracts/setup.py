from setuptools import find_packages, setup

setup(
    name="contracts",
    version="0.1.0",
    author="Aliaksandr Fedaraka",
    author_email="fedorakooo@gmail.com",
    description="Contracts between Platform Core, Interview Runtime and the workers",
    packages=find_packages(exclude=["tests*", "test*"]),
    install_requires=[
        "pydantic>=2.11.7",
    ],
    python_requires=">=3.12",
)
