"""What can go wrong with a skill, in words for the person who asked."""


class SkillError(RuntimeError):
    """It was not done; the message says why and what to do."""


class ConfirmationNeeded(SkillError):
    """Nothing was changed yet: the person must accept ``reasons`` first."""

    def __init__(self, name: str, reasons: list[str]) -> None:
        super().__init__(f'“{name}” needs your OK first.')
        self.name = name
        self.reasons = reasons
