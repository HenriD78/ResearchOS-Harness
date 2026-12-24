from researchos.core.events import Stop

from .types import FileChange, MutationIntent
from researchos.core.workspace import Workspace, digest


def mutate(workspace: Workspace, path: str, transform, *, expected, intent, record_intent):
    path = workspace.relative(path, writing=True)
    with workspace.lock(path):
        original = workspace.snapshot(path, writing=True)
        before = digest(original)
        if intent is not None:
            if intent.result.path != path:
                raise Stop("File operation changed. Create a new plan.")
            if before == intent.result.version:
                return intent.result
            if before != intent.before:
                raise Stop("Workspace file changed after interruption. Create a new plan.")
        if expected is not None and before != expected:
            raise Stop("Workspace file changed since it was read. Create a new plan.")

        data, operation = transform(original)
        result = FileChange(path=path, operation=operation, byte_count=len(data), version=digest(data))
        prepared = MutationIntent(before=before, result=result)
        if intent is None:
            record_intent(prepared)
        elif intent != prepared:
            raise Stop("File operation changed. Create a new plan.")
        if before != result.version:
            workspace.commit(path, data, before)
        return result


def write(workspace: Workspace, path: str, content: str, overwrite=False, **recovery):
    def transform(original):
        if original is not None and not overwrite:
            raise Stop("File exists. Use overwrite=True to replace it.", "needs_input")
        return content.encode("utf-8"), "created" if original is None else "overwritten"

    return mutate(workspace, path, transform, **recovery)
