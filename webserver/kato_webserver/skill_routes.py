"""HTTP routes for the skills on this computer (Settings → Skills, the ``/`` menu).

    GET    /api/skills                 {skills: [{name, description, source, updated_at, …}]}
    POST   /api/skills                 {url, confirmed} → {name, status, skills}
    POST   /api/skills/<name>/update   {confirmed}      → {name, status: updated | newest, skills}
    DELETE /api/skills/<name>          → {skills}

409 with ``reasons`` = nothing was changed yet; send ``confirmed: true`` once the
operator accepted them. Every other refusal is a 400 whose ``error`` says why.
"""

from __future__ import annotations

from flask import Flask, jsonify, request

from agent_skills_core_lib.agent_skills_core_lib import ConfirmationNeeded, SkillError
from kato_core_lib.data_layers.service.skill_library import build_skill_library

SKILL_LIBRARY_KEY = 'SKILL_LIBRARY'


def register_skill_routes(app: Flask) -> None:
    app.config[SKILL_LIBRARY_KEY] = build_skill_library()

    def answer(change=None):
        library = app.config[SKILL_LIBRARY_KEY]
        try:
            result = (change(library) if change else None) or {}
            return jsonify({**result, 'skills': library.installed()})
        except ConfirmationNeeded as exc:
            return jsonify({'error': str(exc), 'name': exc.name, 'reasons': exc.reasons}), 409
        except SkillError as exc:
            return jsonify({'error': str(exc)}), 400
        except OSError as exc:
            app.logger.warning('skills: %s', exc)
            return jsonify({'error': f'The skills folder could not be used: {exc}'}), 500

    def body() -> dict:
        sent = request.get_json(silent=True)
        return sent if isinstance(sent, dict) else {}

    @app.get('/api/skills')
    def list_skills():
        return answer()

    @app.post('/api/skills')
    def add_skill():
        sent = body()
        return answer(lambda library: library.add(sent.get('url'), confirmed=sent.get('confirmed') is True))

    @app.post('/api/skills/<name>/update')
    def update_skill(name: str):
        return answer(lambda library: library.update(name, confirmed=body().get('confirmed') is True))

    @app.delete('/api/skills/<name>')
    def remove_skill(name: str):
        return answer(lambda library: library.remove(name))
