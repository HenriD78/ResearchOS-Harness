from researchos.core.events import Stop

from .write import mutate


def edit(workspace, path: str, old_text: str, new_text: str, **recovery):
    def transform(original):
        if original is None:
            raise Stop("Workspace file not found.", "needs_input")
        try:
            text = original.decode("utf-8")
        except UnicodeDecodeError:
            raise Stop("File is not UTF-8 text.") from None
        if text.count(old_text) != 1 or text.find(old_text) != text.rfind(old_text):
            raise Stop("Edit requires exactly one matching passage.", "needs_input")
        # Work with decoded bytes so line endings outside the replacement survive.
        return text.replace(old_text, new_text, 1).encode("utf-8"), "edited"

    return mutate(workspace, path, transform, **recovery)
