from setuptools import setup, find_namespace_packages

setup(
    name="cli-anything-advbox",
    version="0.1.0",
    description="ADVBOX (software jurídico) CLI via CLI-Anything",
    long_description=open("README.md", encoding="utf-8").read(),
    long_description_content_type="text/markdown",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    entry_points={"console_scripts": ["cli-anything-advbox=cli_anything.advbox.advbox_cli:main"]},
    package_data={"cli_anything.advbox": ["skills/*.md", "prazos/*.json", "prazos/*.md"]},
    install_requires=["click>=8.0", "requests>=2.25"],
    extras_require={"dev": ["pytest>=7.0"]},
    python_requires=">=3.10",
    license="MIT",
)
