"""Task-scoped endpoints for Multi Chat Consultant."""

from flask import jsonify, request
from multi_chat_core_lib.multi_chat_core_lib.service import ConsultationConflict, ConsultationError


def register_consultation_routes(app):
    prefix = '/api/sessions/<task_id>/consultation'

    def service():
        return getattr(app.config.get('AGENT_SERVICE'), 'task_consultation', None)

    def dispatch(task_id, action, *, status=200):
        consultation = service()
        if consultation is None:
            return jsonify({'error': 'Multi Chat Consultant is available once Kato is configured.'}), 503
        try:
            state = action(consultation)
        except ConsultationConflict as exc:
            return jsonify({'error': str(exc)}), 409
        except ConsultationError as exc:
            return jsonify({'error': str(exc)}), 400
        except (OSError, ValueError):
            app.logger.exception('Could not access consultation for %s', task_id)
            return jsonify({'error': 'Could not access the consultation or task plan.'}), 500
        return jsonify({
            'consultation': state,
            'backends': consultation.backends,
            'workspace_ready': consultation.workspace_ready(task_id),
        }), status

    def payload():
        body = request.get_json(silent=True)
        return body if isinstance(body, dict) else {}

    @app.get('/api/agents/<backend>/plan-limits')
    def agent_plan_limits_route(backend):
        # Shown under a model the Consultant could not use because of a usage limit:
        # how much is left and when it resets, where the agent says.
        from kato_core_lib.helpers.agent_plan_limits import agent_plan_limits
        return jsonify(agent_plan_limits(backend))

    @app.get(prefix)
    def get_consultation(task_id):
        return dispatch(task_id, lambda service: service.state(task_id))

    @app.put(prefix)
    def configure_consultation(task_id):
        body = payload()
        return dispatch(task_id, lambda service: service.configure(task_id, body.get('participants'), body.get('master')))

    @app.post(prefix)
    def ask_consultation(task_id):
        body = payload()
        return dispatch(task_id, lambda service: service.ask(
            task_id, body.get('question'), review_of=body.get('review_of'),
        ), status=202)

    @app.patch(prefix)
    def rename_consultation(task_id):
        name = payload().get('name')
        return dispatch(task_id, lambda service: service.rename(task_id, name))

    @app.delete(prefix)
    def stop_consultation(task_id):
        return dispatch(task_id, lambda service: service.stop(task_id))

    @app.post(prefix + '/plan')
    def save_consultation_plan(task_id):
        body = payload()

        def save(service):
            service.save_plan(task_id, body.get('turn_id'), replace=body.get('replace') is True)
            return service.state(task_id)

        return dispatch(task_id, save)
