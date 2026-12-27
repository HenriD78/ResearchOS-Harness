import pytest


@pytest.fixture
def symlink():
    """Some Windows accounts cannot create links without Developer Mode."""
    def create(link, target, *, optional=False):
        try:
            link.symlink_to(target, target_is_directory=target.is_dir())
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            if not optional:
                pytest.skip("Windows did not grant permission to create symlinks")

    return create
