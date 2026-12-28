import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from omegaconf import OmegaConf

from agent_core_lib.agent_core_lib.helpers.lessons_doc_utils import SHARED_SKILLS_DIRECTORY_ENV
from kato_core_lib.data_layers.data_access.lessons_data_access import LessonsDataAccess
from kato_core_lib.data_layers.service.done_announcements import DoneAnnouncements
from kato_core_lib.data_layers.service.lessons_service import FILED_MARKER, LessonsService
from kato_core_lib.data_layers.service.task_lesson_service import TaskLessonService
from kato_core_lib.data_layers.service.task_state_service import TaskStateService
from kato_core_lib.helpers.lessons_path_utils import SHARED_SKILLS_KEY
from kato_core_lib.kato_core_lib import KatoCoreLib, _export_agent_env_from_kato_config
from tests.test_lesson_extraction_timeout import _script
from tests.test_shared_skills_publisher import _PublishedTask, _RepositoryService, _TaskDataAccess


class SkillLessonFilingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.dao = LessonsDataAccess(self.root / 'state')
        self.index = '<!-- skills-index -->\n# Skills index\n'
        self.dao.write_global(self.index)
        self.folder = self.root / 'shared'
        self.topic = self.folder / 'admin' / 'chat.md'
        self.topic.parent.mkdir(parents=True)
        self.topic.write_bytes(b'# Chat\r\n')
        self.env = patch.dict(os.environ, {SHARED_SKILLS_DIRECTORY_ENV: str(self.folder)})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.routes = '1'
        self.reply = FILED_MARKER
        self.change = '- Keep the thread.'
        self.prompts = []
        self.service = LessonsService(self.dao, self.ask, document_editor=self.fail, skill_editor_factory=self.editor)

    def ask(self, prompt):
        return self.routes if 'admin/chat.md' in prompt else 'NO_LESSON'

    def editor(self, path):
        def run(prompt):
            self.prompts.append(prompt)
            draft = Path(path)
            if self.change is None:
                draft.write_text('')
            elif self.change:
                draft.write_text(draft.read_text() + self.change + '\n')
            return self.reply
        return run

    def test_configured_folder_uses_the_scoped_cli_editor_on_a_copy(self):
        binary = _script(self.root, 'claude', """
import sys
from pathlib import Path
prompt = sys.stdin.read()
if 'admin/chat.md' in prompt:
    print('1')
else:
    draft = Path(prompt.splitlines()[0].split(': ', 1)[1])
    assert 'Edit(//' + draft.as_posix().lstrip('/') + ')' in sys.argv
    assert draft.parent.name != 'admin'
    assert draft.read_text() == '# Chat\\n'
    draft.write_text('# Chat\\n- Keep the thread.\\n')
    print('LESSONS_FILED')
""")
        cfg = OmegaConf.create({'claude': {
            'binary': binary, 'model': '', 'lessons_path': str(self.dao.global_path),
        }})
        with patch.dict(os.environ, {
            SHARED_SKILLS_KEY: str(self.folder),
            SHARED_SKILLS_DIRECTORY_ENV: '',
            'KATO_LESSON_EXTRACTION_CWD': str(self.root / 'scratch'),
            'KATO_ARCHITECTURE_DOC_PATH': '',
        }):
            _export_agent_env_from_kato_config()
            service = KatoCoreLib._build_lessons_service(KatoCoreLib.__new__(KatoCoreLib), cfg)
            self.settle()
            self.dao.write_per_task('T1', self.change)
            self.assertTrue(service.file_pending(wait=True))
        self.assertIn(self.change, self.topic.read_text())
        self.assertEqual(self.dao.read_global(), self.index)

    def test_done_files_before_optional_publication_and_preserves_index(self):
        self.dao.write_candidate('task__T1__prompt__a', self.change)
        observed = []
        topic = self.topic

        class Publisher(object):
            def task_done(self, task_id):
                observed.append((task_id, topic.read_text()))

        states = TaskStateService(OmegaConf.create(), _TaskDataAccess())
        finish = _PublishedTask(
            repository_service=_RepositoryService(), task_service=None, task_state_service=states,
            task_publisher=None, workspace_manager=None, shared_skills_publisher=Publisher(),
            lesson_service=TaskLessonService(lessons_service=self.service),
        )
        self.assertTrue(finish.finish_task_planning_session('T1', by_operator=True)['moved_to_review'])
        self.settle()
        self.assertEqual(observed, [('T1', '# Chat\n- Keep the thread.\n')])
        self.assertEqual(self.topic.read_bytes(), b'# Chat\r\n- Keep the thread.\r\n')
        self.assertIn(self.change, self.prompts[0])
        self.assertEqual(self.dao.read_global(), self.index)
        self.assertFalse(self.service.has_pending())
        self.dao.write_candidate('task__T2__prompt__a', '- Another rule')
        self.change = '- Another rule'
        DoneAnnouncements([finish]).task_done('T2', status_only=True)
        self.settle()
        self.assertIn(self.change, self.topic.read_text())
        self.assertEqual(len(observed), 2)

    def settle(self):
        for thread in threading.enumerate():
            if thread.name.startswith(('kato-lesson-extract-T', 'kato-lesson-candidate-task__T')):
                thread.join(5)

    def test_bad_routing_or_incomplete_edits_keep_pending_and_original(self):
        self.dao.write_per_task('T1', self.change)
        for self.routes in ('', '0', '2', '1 1', '../bad.md'):
            self.assertFalse(self.service.file_pending())
        self.routes = '1'
        self.reply = 'unfinished'
        self.assertFalse(self.service.file_pending())
        self.reply = FILED_MARKER
        self.change = None
        self.assertFalse(self.service.file_pending())
        self.assertEqual(self.topic.read_text(), '# Chat\n')
        self.assertTrue(self.service.has_pending())
        self.change = ''
        self.assertTrue(self.service.file_pending())

    def test_no_writable_topics_never_edits_index_or_symlink(self):
        self.topic.unlink()
        self.topic.symlink_to(self.dao.global_path)
        (self.folder / 'workspace-skills-index.md').write_text('routing')
        self.dao.write_per_task('T1', self.change)
        self.assertFalse(self.service.file_pending())
        self.assertEqual(self.prompts, [])
        self.assertEqual(self.dao.read_global(), self.index)

    def test_done_waits_for_slow_prompt_and_retries_failed_routing_before_publish(self):
        started = threading.Event()
        release = threading.Event()
        published = []

        def ask(prompt):
            if 'last correction' in prompt:
                started.set()
                release.wait(5)
                return self.change
            return self.ask(prompt)

        class Publisher(object):
            def task_done(self, task_id):
                published.append(task_id)

        lessons = LessonsService(self.dao, ask, document_editor=self.fail, skill_editor_factory=self.editor)
        tasks = TaskLessonService(lessons_service=lessons)
        tasks.capture_candidate('task__T1__prompt__a', 'last correction')
        self.assertTrue(started.wait(5))
        self.routes = 'invalid'
        tasks.capture_task_lesson('T1', 'finished', publisher=Publisher())
        release.set()
        self.settle()
        self.assertTrue(lessons.has_pending())
        self.assertEqual(published, [])
        self.routes = '1'
        tasks.capture_task_lesson('T1', 'finished', publisher=Publisher())
        self.settle()
        self.assertIn(self.change, self.topic.read_text())
        self.assertEqual(published, ['T1'])

    def test_repeated_done_keeps_an_unfiled_task_lesson(self):
        self.dao.write_per_task('T1', self.change)
        tasks = TaskLessonService(lessons_service=self.service)
        tasks.capture_task_lesson('T1', 'No new information')
        self.settle()
        self.assertIn(self.change, self.topic.read_text())
        self.assertFalse(self.service.has_pending())

    def test_failed_publish_does_not_promote(self):
        class FailedPublish(_PublishedTask):
            def push_task(self, task_id):
                return {'failed_repositories': [{'repository_id': 'core', 'error': 'offline'}]}

        self.dao.write_candidate('task__T1__prompt__a', self.change)
        finish = FailedPublish(
            repository_service=_RepositoryService(), task_service=None,
            task_state_service=TaskStateService(OmegaConf.create(), _TaskDataAccess()),
            task_publisher=None, workspace_manager=None,
            lesson_service=TaskLessonService(lessons_service=self.service),
        )
        result = finish.finish_task_planning_session('T1', by_operator=True)
        self.settle()
        self.assertFalse(result['moved_to_review'])
        self.assertEqual(self.prompts, [])
        self.assertTrue(self.dao.read_candidate('task__T1__prompt__a'))

    def test_lost_skill_metadata_rejects_even_a_full_length_edit(self):
        original = '---\nname: chat\n---\n# Chat\n'
        self.topic.write_text(original)
        self.dao.write_per_task('T1', self.change)

        def strip_metadata(path):
            Path(path).write_text('# Chat\n- Keep the conversation in the same thread.\n')
            return self.editor(path)

        service = LessonsService(self.dao, self.ask, document_editor=self.fail, skill_editor_factory=strip_metadata)
        self.assertFalse(service.file_pending())
        self.assertEqual(self.topic.read_text(), original)
        self.assertTrue(self.service.file_pending())

    def test_changed_topic_is_preserved_and_retried(self):
        self.dao.write_per_task('T1', self.change)
        def concurrent_editor(path):
            self.topic.write_text('# Other edits\n')
            return self.editor(path)
        service = LessonsService(self.dao, self.ask, document_editor=self.fail, skill_editor_factory=concurrent_editor)
        self.assertFalse(service.file_pending())
        self.assertEqual(self.topic.read_text(), '# Other edits\n')
        self.assertTrue(self.service.file_pending())
        self.assertEqual(self.topic.read_text(), '# Other edits\n- Keep the thread.\n')

    def test_disappearing_target_and_router_failure_leave_lessons_pending(self):
        self.dao.write_per_task('T1', self.change)
        def remove_topic(prompt):
            self.topic.unlink()
            return '1'
        def offline(prompt):
            raise TimeoutError('offline')
        for ask in (offline, remove_topic):
            service = LessonsService(self.dao, ask, document_editor=self.fail, skill_editor_factory=self.editor)
            self.assertFalse(service.file_pending())
            self.assertTrue(service.has_pending())

    def test_failed_atomic_replace_leaves_original_and_lesson(self):
        limit = os.pathconf(self.folder, 'PC_NAME_MAX')
        target = self.folder / ('a' * (limit - 3) + '.md')
        self.topic.rename(target)
        self.dao.write_per_task('T1', self.change)
        service = LessonsService(self.dao, lambda prompt: '1', document_editor=self.fail, skill_editor_factory=self.editor)
        self.assertFalse(service.file_pending())
        self.assertTrue(service.has_pending())
        self.assertEqual(target.read_text(), '# Chat\n')

    def test_multiple_topics_route_in_order_and_group_related_rules(self):
        other = self.folder / 'core.md'
        other.write_text('# Core\n')
        self.dao.write_per_task('T1', '- core A\n- chat B\n- core C')
        self.routes = '2 1 2'
        self.assertTrue(self.service.file_pending())
        self.assertEqual(len(self.prompts), 2)
        self.assertIn('core A', self.prompts[0])
        self.assertIn('core C', self.prompts[0])
        self.assertNotIn('chat B', self.prompts[0])
        self.assertIn('chat B', self.prompts[1])
