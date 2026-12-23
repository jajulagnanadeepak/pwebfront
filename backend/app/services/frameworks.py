"""Default build settings for each supported frontend framework.

"Detect automatically" leaves every value empty: the worker fills them from the repository
(see app.services.detection). Choosing a named framework uses its values exactly as shown.
"""

from app.models.enums import Framework
from app.schemas.api import FrameworkPreset


def _npm(framework: Framework, name: str, output: str) -> FrameworkPreset:
    return FrameworkPreset(
        id=framework,
        name=name,
        install_command="npm ci",
        build_command="npm run build",
        output_directory=output,
    )


FRAMEWORK_PRESETS = [
    FrameworkPreset(
        id=Framework.AUTO,
        name="Detect automatically",
        install_command=None,
        build_command=None,
        output_directory=None,
    ),
    _npm(Framework.VITE, "Vite", "dist"),
    _npm(Framework.NEXTJS_STATIC, "Next.js (static export)", "out"),
    _npm(Framework.REACT, "Create React App", "build"),
    _npm(Framework.VUE, "Vue", "dist"),
    _npm(Framework.SVELTE, "SvelteKit (static adapter)", "build"),
    _npm(Framework.ANGULAR, "Angular", "dist/browser"),
    _npm(Framework.ASTRO, "Astro", "dist"),
    FrameworkPreset(
        id=Framework.STATIC,
        name="Plain HTML",
        install_command=None,
        build_command=None,
        output_directory=".",
    ),
    _npm(Framework.OTHER, "Other", "dist"),
]
