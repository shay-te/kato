from kato_core_lib.helpers.kato_settings_store_utils import read_kato_settings


CLAUDE_MODEL_KEY = 'KATO_CLAUDE_MODEL'


def live_claude_model(configured: str) -> str:
    """Use the saved default, including an explicit return to Claude's own default."""
    return read_kato_settings().get(CLAUDE_MODEL_KEY, configured).strip()
