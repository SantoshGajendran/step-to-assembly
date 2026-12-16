"""FastAPI domain routers registered onto the main application."""

from . import (
    bom,
    export,
    health,
    jobs,
    ml,
    projects,
    revisions,
    sequencing,
    simulation,
    variants,
)

ALL_ROUTERS = (
    jobs.router,
    projects.router,
    variants.router,
    revisions.router,
    sequencing.router,
    simulation.router,
    export.router,
    bom.router,
    ml.router,
    health.router,
)

__all__ = ["ALL_ROUTERS"]
