from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import pytest

_PLOTFILES = Path(
    r"C:\TeklaStructuresModels\Reference DIGI-STEEL TEKLA-EXTEND-V11.0 1"
    r"\Reference DIGI-STEEL TEKLA-EXTEND-V11.0\PlotFiles"
)
B50_PDF = Path(os.environ.get("B50_PDF", _PLOTFILES / "Merk B50 - MERK.pdf"))
B48_PDF = Path(os.environ.get("B48_PDF", _PLOTFILES / "Merk B48 - MERK.pdf"))
B34_PDF = Path(os.environ.get("B34_PDF", _PLOTFILES / "Merk B34 - MERK.pdf"))


@dataclass
class B50Run:
    project: object
    diag: dict

    @property
    def assembly(self):
        return self.project.sheets[0].assemblies[0]


@pytest.fixture(scope="session")
def b50() -> B50Run:
    from src.pipeline import run

    project, diag = run(B50_PDF, schema="IFC2X3")
    return B50Run(project=project, diag=diag)


@pytest.fixture(scope="session")
def b50_ifc(tmp_path_factory) -> Path:
    from src.cli import convert

    out = tmp_path_factory.mktemp("b50_ifc")
    result = convert(B50_PDF, out, schema="IFC2X3", author="pytest")
    return Path(result["outputs"]["IFC draft"])


@pytest.fixture(scope="session")
def b34() -> B50Run:
    from src.pipeline import run

    project, diag = run(B34_PDF, schema="IFC2X3")
    return B50Run(project=project, diag=diag)


@pytest.fixture(scope="session")
def b48() -> B50Run:
    from src.pipeline import run

    project, diag = run(B48_PDF, schema="IFC2X3")
    return B50Run(project=project, diag=diag)
