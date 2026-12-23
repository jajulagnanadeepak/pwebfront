from enum import StrEnum


class UserRole(StrEnum):
    ADMIN = "admin"
    MEMBER = "member"


class Framework(StrEnum):
    # Detect everything from the repository; any command or folder the project sets wins.
    AUTO = "auto"
    NEXTJS_STATIC = "nextjs-static"
    VITE = "vite"
    REACT = "react"
    VUE = "vue"
    SVELTE = "svelte"
    ANGULAR = "angular"
    ASTRO = "astro"
    STATIC = "static"
    OTHER = "other"


class RepositoryProvider(StrEnum):
    GITHUB = "github"
    GITLAB = "gitlab"
    BITBUCKET = "bitbucket"
    OTHER = "other"


class DeploymentStatus(StrEnum):
    QUEUED = "queued"
    CLONING = "cloning"
    INSTALLING = "installing"
    BUILDING = "building"
    PACKAGING = "packaging"
    READY = "ready"
    FAILED = "failed"
    CANCELLED = "cancelled"


# A worker holds a deployment while it is in one of these.
ACTIVE_STATUSES = frozenset(
    {
        DeploymentStatus.CLONING,
        DeploymentStatus.INSTALLING,
        DeploymentStatus.BUILDING,
        DeploymentStatus.PACKAGING,
    }
)
FINISHED_STATUSES = frozenset(
    {DeploymentStatus.READY, DeploymentStatus.FAILED, DeploymentStatus.CANCELLED}
)


class Environment(StrEnum):
    PRODUCTION = "production"
    PREVIEW = "preview"


class LogStream(StrEnum):
    STDOUT = "stdout"
    STDERR = "stderr"
    SYSTEM = "system"


class BuildStep(StrEnum):
    SETUP = "setup"
    CLONE = "clone"
    DETECT = "detect"
    INSTALL = "install"
    BUILD = "build"
    PACKAGE = "package"


class DomainStatus(StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"


class ArtifactKind(StrEnum):
    STATIC_BUNDLE = "static_bundle"
    CONTAINER_IMAGE = "container_image"


class ReleaseStatus(StrEnum):
    """Whether a ready deployment's files are unpacked where the web server can serve them."""

    PENDING = "pending"  # The hosting agent will unpack it.
    AVAILABLE = "available"  # Unpacked; it can be published and made live.
    FAILED = "failed"  # Could not be unpacked; release_error says why.
    REMOVED = "removed"  # Files taken down by clean-up or on request.


class DeploymentTrigger(StrEnum):
    MANUAL = "manual"
    REDEPLOY = "redeploy"
    WEBHOOK = "webhook"
    LOCAL = "local"
