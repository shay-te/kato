import os
import re
import shutil
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from core_lib.data_layers.service.service import Service
from omegaconf import OmegaConf

from kato_core_lib.data_layers.data.fields import RepositoryFields
from kato_core_lib.data_layers.data_access.pull_request_data_access import PullRequestDataAccess
from kato_core_lib.data_layers.service.connection_health import provider_label
from kato_core_lib.helpers.git_host_refusal_utils import git_host_settings_place
from kato_core_lib.helpers.kato_tag_utils import repository_id_from_tag
from kato_core_lib.helpers.logging_utils import configure_logger
from kato_core_lib.helpers.release_notes_settings_utils import workspaces_root
from git_core_lib.git_core_lib.helpers.repository_discovery_utils import (
    build_discovered_repository,
    discover_git_repositories,
    display_name_from_repo_slug,
    parse_git_remote_url,
    remote_web_base_url,
    repository_id_from_name,
    branch_pull_requests_url_for_remote,
    review_url_for_remote,
)
from git_core_lib.git_core_lib.helpers.ssh_alias_utils import remote_with_real_host
from repository_core_lib.repository_core_lib.helpers.provider_utils import (
    default_provider_base_url,
    fallback_web_base_url,
    missing_pull_request_token_message,
    provider_from_url_string,
)
from repository_core_lib.repository_core_lib.repository_core_lib import RepositoryCoreLib
from utils_core_lib.utils_core_lib.text_utils import (
    normalized_lower_text,
    normalized_text,
    text_from_attr,
)
from kato_core_lib.validation.repository_denylist import denied_ids


class RepositoryIgnoredByConfigError(ValueError):
    """Raised when a task tag points at a folder in the ignore list.

    Distinct from the generic "no repository matched" failure so the
    task-failure handler can post an actionable comment instead of the
    catch-all "kato could not safely process this task" message.
    """


def _with_article(name: str) -> str:
    """"a GitHub", "an Azure DevOps"."""
    return f'{"an" if name[:1].upper() in "AEIOU" else "a"} {name}'


def _missing_bitbucket_email_message(repository_id: str) -> str:
    return (
        f'missing Bitbucket API email for repository {repository_id}; add your Atlassian '
        f'account email in {git_host_settings_place("bitbucket")}'
    )


class PullRequestApiNotSetUp(ValueError):
    """The pull request API of a repository's host is not set up (no token, no
    address, an unknown host…). A settings problem with its own words, never
    a crash: callers say it in one line, without a traceback."""


class RepositoryInventoryService(Service):
    """Own repository inventory, discovery, access configuration, and repository lookup."""
    _GENERIC_DISCOVERED_FOLDER_NAMES = {
        'project',
        'projects',
        'repo',
        'repos',
        'repository',
        'workspace',
    }

    def __init__(self, repositories_config, max_retries: int = 1) -> None:
        self.logger = configure_logger(self.__class__.__name__)
        self._max_retries = max_retries
        self._provider_api_defaults = self._provider_api_defaults_from_source(
            repositories_config
        )
        self._repositories_config = repositories_config
        self._tag_cache: dict[str, object] = {}
        # task_id -> tags kato recorded on the task itself (see
        # ``attach_kato_task_tags``). None until the host wires it.
        self._kato_task_tags = None
        # (task id, tag) pairs already warned about, see ``_warn_tag_left_out``.
        self._tags_left_out: set[tuple[str, str]] = set()
        # Explicit ``kato.repositories`` config is materialised
        # immediately — it's just a dict→namespace transform, so there
        # is no I/O cost. Validation (duplicate id / alias detection)
        # runs on first read via ``_ensure_repositories`` so callers
        # still get a clear error from ``validate_connections`` and
        # from the first task lookup. The expensive
        # ``repository_root_path`` walk is deferred to the first task.
        explicit = self._explicit_repositories_from_config(repositories_config)
        self._repositories: list[object] | None = explicit if explicit else None
        self._inventory_validated = False
        # True once the inventory came from an auto-discovery walk of
        # ``repository_root_path`` (vs an explicit ``kato.repositories``
        # list). Discovery derives aliases from folder name + origin slug, so
        # two clones of the same remote (``foo`` and ``foo-new``) unavoidably
        # collide on the slug alias — which must NOT take the whole inventory
        # down. Explicit config collisions stay fatal (a real mistake to fix).
        # Set True in ``_load_repositories`` when the root walk supplies the
        # inventory; explicit config (materialised above) is never discovery.
        self._inventory_from_discovery = False
        # Guards the check-then-populate sequence in ``_ensure_repositories``.
        # The background warm-up thread (``AgentService.warm_up_repository_inventory``)
        # and a concurrent webserver request thread (e.g. GET /api/repositories,
        # served with threaded=True) can both observe ``self._repositories is
        # None`` before either finishes its disk walk; without a lock, whichever
        # finishes LAST overwrites the other's already-filtered/validated result
        # with its own raw list — and since ``_inventory_validated`` is already
        # True by then, the denylist filter and duplicate-alias validation never
        # run on that overwrite. This silently and PERMANENTLY (until restart)
        # bypasses KATO_REPOSITORY_DENYLIST.
        self._inventory_lock = threading.Lock()

    @classmethod
    def _explicit_repositories_from_config(cls, repository_source) -> list[object]:
        if not cls._looks_like_repository_settings(repository_source):
            return cls._normalized_repositories(repository_source)
        return cls._normalized_repositories(
            getattr(repository_source, 'repositories', None),
        )

    @property
    def repositories(self) -> list[object]:
        return list(self._ensure_repositories())

    def inventory_for_picker(self) -> list[object]:
        """List the current checkouts, refreshing disk discovery for the chooser."""
        return list(self._ensure_repositories(refresh=True, allow_empty=True))

    def _ensure_repositories(self, *, refresh: bool = False, allow_empty: bool = False) -> list[object]:
        with self._inventory_lock:
            reload_inventory = self._repositories is None or (refresh and self._inventory_from_discovery)
            if reload_inventory or not self._inventory_validated:
                repositories, from_discovery = (
                    self._load_repositories(self._repositories_config) if reload_inventory
                    else (self._repositories, self._inventory_from_discovery)
                )
                repositories = self._filter_denied_repositories(repositories)
                if repositories or not allow_empty:
                    self._validate_inventory(repositories, from_discovery=from_discovery)
                self._repositories = repositories
                self._inventory_from_discovery = from_discovery
                self._inventory_validated = bool(repositories)
                if reload_inventory:
                    self._tag_cache = {}
            return self._repositories

    def _filter_denied_repositories(self, repositories: list[object]) -> list[object]:
        """Drop entries whose id appears in ``KATO_REPOSITORY_DENYLIST``.

        Filtering is the last step before validation so it applies to
        both explicit ``kato.repositories`` config and root-walk
        discovery. Each removal is logged at WARNING with the repo id —
        operator needs visible evidence the policy fired, otherwise a
        missing repo looks like a config bug.
        """
        denied = denied_ids()
        if not denied:
            return repositories
        kept: list[object] = []
        for repository in repositories:
            repo_id = normalized_lower_text(text_from_attr(repository, 'id'))
            if repo_id and repo_id in denied:
                self.logger.warning(
                    'repository "%s" filtered out by KATO_REPOSITORY_DENYLIST',
                    repo_id,
                )
                continue
            kept.append(repository)
        return kept

    def validate_connections(self) -> None:
        # Auto-discovery and per-repo git-access checks are deferred to
        # the first task that uses a given repo (see
        # ``RepositoryService._prepare_task_repository``). Startup only
        # validates whatever is already loaded — typically the explicit
        # ``kato.repositories`` config, which is cheap to inspect.
        from kato_core_lib.validation.repository_connections import (
            RepositoryConnectionsValidator,
        )

        RepositoryConnectionsValidator(self).validate()

    def attach_kato_task_tags(self, kato_task_tags) -> None:
        """Wire ``task_id -> [tag, ...]`` for the tags kato holds itself.

        Repository tags (``kato:repo:<id>``) are read from the tracker's tags
        AND from these, so a repo the operator adds from kato counts without
        the tracker ever being asked to carry a tag it may refuse.
        """
        self._kato_task_tags = kato_task_tags

    def resolve_task_repositories(self, task) -> list[object]:
        planned_repositories = self._repositories_from_plan_footer(task)
        if planned_repositories:
            return self._with_tagged_repositories(task, planned_repositories)
        tagged_repositories = self._repositories_from_task_tags(task)
        if tagged_repositories:
            return tagged_repositories
        repositories = self._ensure_repositories()
        searchable_text = f'{task.summary}\n{task.description}'.lower()
        matches = [
            repository
            for repository in repositories
            if self._repository_matches(searchable_text, repository)
        ]
        if matches:
            return matches
        # Single-repo workspaces: skip the tag/description ceremony — there's
        # only one possible answer. Multi-repo setups still raise so the user
        # has to be explicit about which repos a task touches.
        if len(repositories) == 1:
            return [repositories[0]]
        raise ValueError(f'no configured repository matched task {task.id}')

    def _with_tagged_repositories(self, task, planned: list[object]) -> list[object]:
        """The footer's repositories plus the ones the task's tags name.

        A plan sub-task always works where its footer says: the footer is what
        every kato can read. Tags only add to that, from either place — the
        ticket (a ``kato:repo:`` tag the operator put on the sub-task) or this
        kato ("+ Add repository", recorded in the workspace metadata). Both are
        a deliberate choice made after the footer was written. Reading the
        footer alone left them silently doing nothing: the ticket's tag was
        never seen, and an add saved its tag, cloned nothing and said "already
        cloned". Another kato may name a repository differently, so a tag that
        matches nothing here is left out rather than failing the sub-task.
        """
        repositories = list(planned)
        known = {str(getattr(repository, 'id', '') or '') for repository in repositories}
        matched, unmatched = self._match_repository_tags(task, self._all_repository_tags(task))
        for repository_tag in unmatched:
            self._warn_tag_left_out(task, repository_tag)
        for repository in matched:
            repo_id = str(getattr(repository, 'id', '') or '')
            if repo_id not in known:
                known.add(repo_id)
                repositories.append(repository)
        return repositories

    def _warn_tag_left_out(self, task, repository_tag: str) -> None:
        """Once per task and tag: resolution runs on every scan."""
        key = (str(getattr(task, 'id', '') or ''), normalized_lower_text(repository_tag))
        if key in self._tags_left_out:
            return
        self._tags_left_out.add(key)
        self.logger.warning(
            'task %s: the repository tag %s matches nothing in the inventory, so it is left out',
            key[0], repository_tag,
        )

    def _repositories_from_plan_footer(self, task) -> list[object]:
        """A plan's sub-task names where it works in its own description (by
        each repository's name on its git host — the same for every kato), read
        before tags, which another kato may not see or may name differently."""
        from kato_core_lib.data_layers.service.plan_queue.step_footer import parse_footer

        footer = parse_footer(getattr(task, 'description', ''))
        if footer is None or not footer.repositories:
            return []
        found: list[object] = []
        missing: list[str] = []
        for label in footer.repositories:
            repository = self._resolve_repository_for_tag(label)
            if repository is None:
                missing.append(label)
            elif repository not in found:
                found.append(repository)
        if missing:
            raise ValueError(
                f'task {task.id} works in {", ".join(missing)}, which this kato has no repository for',
            )
        return found

    def _repositories_from_task_tags(self, task) -> list[object]:
        repository_tags = self._all_repository_tags(task)
        if not repository_tags:
            return []
        matched, _unmatched = self._match_repository_tags(task, repository_tags)
        if not matched:
            raise ValueError(
                f'no configured repository matched repo tags on task {task.id}'
            )
        return matched

    def _all_repository_tags(self, task) -> list[str]:
        """The repo ids named by the ticket's tags and by kato's own."""
        return [*self._repository_tags(task), *self._kato_repository_tags(task)]

    def _match_repository_tags(
        self, task, repository_tags: list[str],
    ) -> tuple[list[object], list[str]]:
        """The repositories these tags name, and the tags that named none."""
        ignored_lower = {
            folder.lower()
            for folder in self._ignored_repository_folders(self._repositories_config)
        }
        matched: list[object] = []
        unmatched: list[str] = []
        seen_ids: set[str] = set()
        rejected_by_ignore: list[str] = []
        for repository_tag in repository_tags:
            if normalized_lower_text(repository_tag) in ignored_lower:
                rejected_by_ignore.append(repository_tag)
                continue
            repository = self._resolve_repository_for_tag(repository_tag)
            if repository is None:
                unmatched.append(repository_tag)
                continue
            repo_id = str(getattr(repository, 'id', '') or '')
            if repo_id in seen_ids:
                continue
            seen_ids.add(repo_id)
            matched.append(repository)
        if rejected_by_ignore:
            raise RepositoryIgnoredByConfigError(
                f'task {task.id} references repositories that are in '
                f'KATO_IGNORED_REPOSITORY_FOLDERS: '
                f'{", ".join(rejected_by_ignore)}. '
                f'Either remove the kato:repo:<name> tag from the task or '
                f'remove the folder from KATO_IGNORED_REPOSITORY_FOLDERS.'
            )
        return matched, unmatched

    def _resolve_repository_for_tag(self, repository_tag: str):
        """Find the inventory entry for a ``kato:repo:<tag>`` value.

        Order of operations (cheapest first):
        1. In-memory cache from a previous resolution this run.
        2. Direct folder lookup at ``<repository_root_path>/<tag>/`` —
           if it's a real git checkout, build a single inventory entry
           and cache it. Avoids walking the whole tree just to clone
           one repo whose name we already know.
        3. Fall back to the full inventory (forces a one-time walk if
           we haven't done it yet) and match by id / alias / slug.

        Returns ``None`` when no candidate matches.
        """
        tag_key = normalized_lower_text(repository_tag)
        if not tag_key:
            return None
        cache = self._tag_cache
        cached = cache.get(tag_key)
        if cached is not None:
            return cached
        direct = self._discover_repository_at_named_folder(repository_tag)
        if direct is not None:
            cache[tag_key] = direct
            return direct
        for repository in self._ensure_repositories():
            if self._repository_matches(repository_tag, repository):
                cache[tag_key] = repository
                return repository
        return None

    def _discover_repository_at_named_folder(self, repository_tag: str):
        """Try to recognize a repo at ``<repository_root_path>/<tag>/``.

        Returns a fully-formed inventory entry on hit, or ``None`` on
        miss. The entry is constructed identically to the auto-discovery
        path so downstream code can't tell the difference.
        """
        normalized_tag = normalized_text(repository_tag)
        if not normalized_tag or os.sep in normalized_tag or '/' in normalized_tag:
            return None
        root_path = text_from_attr(self._repositories_config, 'repository_root_path')
        if not root_path:
            return None
        candidate_dir = Path(root_path).expanduser() / normalized_tag
        if not candidate_dir.is_dir():
            return None
        if not (candidate_dir / '.git').exists():
            return None
        ignored = {
            folder.lower()
            for folder in self._ignored_repository_folders(self._repositories_config)
        }
        if candidate_dir.name.lower() in ignored:
            return None
        try:
            discovered = build_discovered_repository(candidate_dir.resolve())
        except OSError as exc:
            # Surface the cause so operators investigating "task X
            # says no repository matched" can see that the folder
            # WAS there but couldn't be read (permission denied,
            # filesystem error, etc.). Previously silently dropped.
            self.logger.warning(
                'skipping repository folder %s during discovery: %s',
                candidate_dir, exc,
            )
            return None
        return self._build_repository_entry(discovered)

    def _build_repository_entry(self, discovered) -> object:
        local_path = normalized_text(discovered.local_path)
        folder_name = os.path.basename(local_path)
        repo_slug = normalized_text(discovered.repo_slug or folder_name)
        linked_worktree = discovered.linked_worktree
        repository_name = folder_name if linked_worktree else self._discovered_repository_name(folder_name, repo_slug)
        aliases = [folder_name] if linked_worktree else [folder_name, repo_slug]
        return SimpleNamespace(
            id=repository_id_from_name(repository_name),
            display_name=display_name_from_repo_slug(repository_name),
            local_path=local_path,
            provider=normalized_text(discovered.provider),
            remote_url=normalized_text(discovered.remote_url),
            owner=normalized_text(discovered.owner),
            repo_slug=repo_slug,
            linked_worktree=linked_worktree,
            aliases=[alias for alias in aliases if alias],
        )

    def get_repository(self, repository_id: str):
        for repository in self._ensure_repositories():
            if repository.id == repository_id:
                return repository
        direct = self._discover_repository_at_named_folder(repository_id)
        if direct is not None:
            return direct
        raise ValueError(f'unknown repository id: {repository_id}')

    def _validate_inventory(self, repositories, *, from_discovery: bool) -> None:
        if not repositories:
            raise ValueError('at least one repository must be configured')

        seen_repository_ids: set[str] = set()
        seen_aliases: dict[str, str] = {}
        for repository in repositories:
            if repository.id in seen_repository_ids:
                raise ValueError(f'duplicate repository id: {repository.id}')
            seen_repository_ids.add(repository.id)
            for alias in self._repository_aliases(repository):
                if alias in seen_aliases and seen_aliases[alias] != repository.id:
                    # An alias claimed by two DIFFERENT repos. In explicit
                    # config that's an operator mistake worth stopping for.
                    # In an AUTO-DISCOVERED inventory it's unavoidable — two
                    # clones of one remote in ``foo`` and ``foo-new`` share
                    # the origin slug — and raising here would empty the
                    # WHOLE inventory (the add-repo picker showed nothing and
                    # task pickup crashed). Keep the alias on its first owner,
                    # warn, and carry on; repos still resolve by their unique
                    # ids and folder aliases.
                    if from_discovery:
                        self.logger.warning(
                            'auto-discovery: alias "%s" is shared by "%s" and '
                            '"%s"; keeping it on "%s". Resolving a task to a '
                            'repo by that ambiguous name may be unreliable — '
                            'rename one folder if it matters.',
                            alias, seen_aliases[alias], repository.id,
                            seen_aliases[alias],
                        )
                        continue
                    raise ValueError(
                        f'duplicate repository alias "{alias}" for '
                        f'{seen_aliases[alias]} and {repository.id}'
                    )
                seen_aliases[alias] = repository.id

    @staticmethod
    def _normalized_repositories(repositories_config) -> list[object]:
        if repositories_config is None:
            return []
        if isinstance(repositories_config, list):
            return list(repositories_config)
        if hasattr(repositories_config, '__iter__') and not isinstance(repositories_config, str):
            try:
                return list(repositories_config)
            except TypeError:
                return [repositories_config]
        return [repositories_config]

    def _load_repositories(self, repository_source) -> tuple[list[object], bool]:
        if self._looks_like_repository_settings(repository_source):
            configured_repositories = self._normalized_repositories(
                getattr(repository_source, 'repositories', None)
            )
            if configured_repositories:
                return configured_repositories, False
            return self._discover_repositories_from_root(repository_source), True
        return self._normalized_repositories(repository_source), False

    @staticmethod
    def _provider_api_defaults_from_source(repository_source) -> dict[str, dict[str, str]]:
        def provider_values(attribute: str) -> dict[str, str]:
            provider_cfg = getattr(repository_source, attribute, None)
            return {
                RepositoryFields.PROVIDER_BASE_URL: text_from_attr(provider_cfg, 'base_url'),
                'token': text_from_attr(provider_cfg, 'token'),
                'username': text_from_attr(provider_cfg, 'username'),
                'api_email': text_from_attr(provider_cfg, 'api_email'),
            }

        return {
            'github': provider_values('github_issues'),
            'gitlab': provider_values('gitlab_issues'),
            'bitbucket': provider_values('bitbucket_issues'),
            'azure': provider_values('azure_repos'),
        }

    @staticmethod
    def _looks_like_repository_settings(repository_source) -> bool:
        if repository_source is None:
            return False
        return any(
            hasattr(repository_source, attribute)
            for attribute in (
                'repositories',
                'repository_root_path',
            )
        )

    def _discover_repositories_from_root(self, repository_source) -> list[object]:
        root_path = text_from_attr(repository_source, 'repository_root_path')
        if not root_path:
            return []
        ignored_folders = self._ignored_repository_folders(repository_source)
        # kato's own task clones are copies of what is found here, not
        # repositories: with the workspaces folder inside the root, each one
        # was a second "<repo>", and the inventory refused the whole list.
        discovered = discover_git_repositories(
            root_path, ignored_folders, skipped_paths=[workspaces_root()],
        )
        return self._one_repository_per_id(
            [self._build_repository_entry(repository) for repository in discovered],
        )

    def _one_repository_per_id(self, repositories: list[object]) -> list[object]:
        """One repository per id: the folder closest to the root.

        An id comes from the folder's name, so two folders with one name (a
        backup copy, ``old/api`` beside ``api``) share it. Refusing that emptied
        the WHOLE inventory: every repository lost its source folder and its
        pull requests, over a folder no task even used. The closest is also what
        ``kato:repo:<id>`` finds at ``<root>/<id>``, so the two agree.
        """
        kept: dict[str, object] = {}
        closest_first = sorted(repositories, key=lambda found: len(Path(found.local_path).parts))
        for repository in closest_first:
            owner = kept.setdefault(repository.id, repository)
            if owner is not repository:
                self.logger.warning(
                    'auto-discovery: %s and %s are both repository "%s"; using %s. '
                    'Rename one folder, or add it to KATO_IGNORED_REPOSITORY_FOLDERS, '
                    'if that is the wrong one.',
                    owner.local_path, repository.local_path, repository.id, owner.local_path,
                )
        return [repository for repository in repositories if kept[repository.id] is repository]

    @classmethod
    def _discovered_repository_name(cls, folder_name: str, repo_slug: str) -> str:
        normalized_folder_name = normalized_text(folder_name)
        normalized_repo_slug = normalized_text(repo_slug)
        if normalized_repo_slug and (
            not normalized_folder_name
            or normalized_folder_name.lower() in cls._GENERIC_DISCOVERED_FOLDER_NAMES
        ):
            return normalized_repo_slug
        return normalized_folder_name or normalized_repo_slug

    @staticmethod
    def _ignored_repository_folders(repository_source) -> list[str]:
        ignored_folders = getattr(repository_source, 'ignored_repository_folders', [])
        if isinstance(ignored_folders, str):
            ignored_folders = ignored_folders.split(',')
        return [
            normalized_text(folder)
            for folder in (ignored_folders or [])
            if normalized_text(folder)
        ]

    def _repository_matches(self, searchable_text: str, repository) -> bool:
        return any(
            self._keyword_matches(searchable_text, keyword)
            for keyword in self._repository_aliases(repository)
        )

    @staticmethod
    def _keyword_matches(searchable_text: str, keyword: str) -> bool:
        if not keyword:
            return False
        pattern = rf'(?<![a-z0-9_.-]){re.escape(keyword.lower())}(?![a-z0-9_.-])'
        return re.search(pattern, searchable_text) is not None

    @staticmethod
    def _repository_aliases(repository) -> list[str]:
        local_path_alias = os.path.basename(text_from_attr(repository, 'local_path'))
        if local_path_alias in {'', '.'}:
            local_path_alias = ''
        aliases = [
            normalized_lower_text(text_from_attr(repository, 'id')),
            normalized_lower_text(text_from_attr(repository, 'display_name')),
            local_path_alias.lower(),
        ]
        if not getattr(repository, 'linked_worktree', False):
            aliases.append(normalized_lower_text(text_from_attr(repository, 'repo_slug')))
        for alias in getattr(repository, 'aliases', []) or []:
            aliases.append(normalized_lower_text(alias))
        return [alias for alias in aliases if alias]

    def _recorded_task_tags(self, task_id: str) -> list[str]:
        """The tags kato recorded on the task itself."""
        # No id = a task still being created ("New task" resolves its
        # repositories first): it has no workspace to ask yet.
        if self._kato_task_tags is None or not task_id:
            return []
        try:
            return list(self._kato_task_tags(task_id) or [])
        except Exception:
            # A workspace that cannot be read must not stop the tracker's own
            # tags from resolving the task.
            self.logger.exception('could not read kato-side tags for task %s', task_id)
            return []

    def _kato_repository_tags(self, task) -> list[str]:
        """The repo ids named by tags kato recorded on ``task`` itself."""
        recorded = self._recorded_task_tags(str(getattr(task, 'id', '') or ''))
        return [
            repository_tag
            for repository_tag in map(repository_id_from_tag, recorded)
            if repository_tag
        ]

    @staticmethod
    def _repository_tags(task) -> list[str]:
        raw_tags = getattr(task, 'tags', []) or []
        if isinstance(raw_tags, str):
            raw_tags = [raw_tags]
        repository_tags: list[str] = []
        for raw_tag in raw_tags:
            if isinstance(raw_tag, dict):
                tag_text = raw_tag.get('name', '')
            else:
                tag_text = getattr(raw_tag, 'name', raw_tag)
            repository_tag = repository_id_from_tag(tag_text)
            if repository_tag:
                repository_tags.append(repository_tag)
        return repository_tags

    @staticmethod
    def _validate_local_path(repository) -> None:
        local_path = text_from_attr(repository, 'local_path')
        if not local_path or not os.path.isdir(local_path):
            raise ValueError(
                f'missing local repository path for {repository.id}: {local_path or "<empty>"}'
            )

    @staticmethod
    def _validate_git_remote_auth(repository) -> None:
        remote_url = text_from_attr(repository, 'remote_url')
        if not RepositoryInventoryService._uses_ssh_remote(remote_url):
            return
        if shutil.which('ssh') is None:
            raise ValueError(
                f'repository {repository.id} uses an SSH git remote but the ssh executable is not available on PATH; '
                'install OpenSSH (or rebuild the Kato image with openssh-client)'
            )
        # Windows uses a named pipe (``\\.\pipe\openssh-ssh-agent``) for
        # ssh-agent rather than a Unix-domain socket; ``SSH_AUTH_SOCK``
        # is typically unset and ``os.path.exists`` returns False on
        # named pipes anyway. Trust ``ssh`` to find its agent on Windows
        # and only enforce the socket check on POSIX.
        if os.name == 'nt':
            return
        ssh_auth_sock = normalized_text(os.getenv('SSH_AUTH_SOCK', ''))
        if not ssh_auth_sock:
            raise ValueError(
                f'repository {repository.id} uses an SSH git remote but SSH_AUTH_SOCK is not configured'
            )
        if not os.path.exists(ssh_auth_sock):
            raise ValueError(
                f'repository {repository.id} uses an SSH git remote but SSH_AUTH_SOCK does not exist: '
                f'{ssh_auth_sock}'
            )

    @staticmethod
    def _uses_ssh_remote(remote_url: str) -> bool:
        normalized = normalized_lower_text(remote_url)
        return normalized.startswith('ssh://') or bool(re.match(r'^[^@]+@[^:]+:.+', normalized))

    def _prepare_repository_access(self, repository) -> None:
        self._prepare_repository_git_access(repository)
        self._prepare_pull_request_api(repository)

    def _prepare_repository_git_access(self, repository) -> None:
        self._validate_local_path(repository)
        self._validate_git_remote_auth(repository)
        self._prepare_repository_git_auth(repository)

    def _prepare_repository_git_auth(self, repository) -> None:
        if normalized_lower_text(text_from_attr(repository, 'provider')) != 'bitbucket':
            return
        username = self._resolved_bitbucket_username(repository)
        if username:
            setattr(repository, RepositoryFields.BITBUCKET_USERNAME, username)

    def _validate_repository_git_access(self, repository) -> None:
        local_path = text_from_attr(repository, 'local_path')
        try:
            self._run_git(
                local_path,
                ['ls-remote', 'origin', 'HEAD'],
                f'failed to validate git access for repository at {local_path}',
                repository,
            )
        except RuntimeError as exc:
            error_text = str(exc)
            error_detail = error_text.split(': ', 1)[1] if ': ' in error_text else error_text
            if (
                'could not read Password' in error_text
                or 'terminal prompts disabled' in error_text
            ):
                raise RuntimeError(
                    f'[Error] {local_path} missing git permissions. cannot work. '
                    f'{error_detail}'
                ) from None
            raise RuntimeError(
                f'[Error] {local_path} git validation failed. {error_detail}'
            ) from None

    def _prepare_pull_request_api(self, repository) -> None:
        provider = self._resolved_pull_request_provider(repository)
        provider_base_url, token = self._resolved_pull_request_api_values(
            repository,
            provider,
        )
        api_email = (
            self._resolved_bitbucket_api_email(repository) if provider == 'bitbucket' else ''
        )
        self._validate_pull_request_api_values(
            repository.id,
            provider,
            provider_base_url,
            token,
            api_email,
        )
        self._apply_pull_request_api_values(
            repository,
            provider,
            provider_base_url,
            token,
            api_email,
        )

    def _resolved_pull_request_provider(self, repository) -> str:
        provider = normalized_lower_text(text_from_attr(repository, 'provider'))
        if provider:
            return provider
        provider_base_url = text_from_attr(repository, RepositoryFields.PROVIDER_BASE_URL)
        provider = provider_from_url_string(provider_base_url)
        if provider:
            return provider
        remote_url = self._remote_for_addresses(repository)
        provider = provider_from_url_string(remote_url) or self._provider_at_host_of(remote_url)
        if provider:
            return provider
        raise PullRequestApiNotSetUp(self._unknown_provider_message(repository.id, remote_url))

    @staticmethod
    def _remote_for_addresses(repository) -> str:
        """The remote to work a web or API address out from.

        Not ``remote_url`` itself for an SSH alias, whose name is not a host.
        Never written back: a push compares ``remote_url`` with the clone's.
        """
        return remote_with_real_host(text_from_attr(repository, 'remote_url'))

    def _provider_at_host_of(self, remote_url: str) -> str:
        """The provider whose API the operator's settings put on this host.

        A self-hosted GitHub or GitLab has no telling name, but a base URL on
        the same host already says what it is.
        """
        host = urlparse(remote_web_base_url(remote_url)).hostname
        for provider, values in self._provider_api_defaults.items():
            base_url = values.get(RepositoryFields.PROVIDER_BASE_URL, '')
            if host and urlparse(base_url).hostname == host:
                return provider
        return ''

    @staticmethod
    def _unknown_provider_message(repository_id: str, remote_url: str) -> str:
        """Says which of the two causes it is: they read alike in a log, and
        need different fixes."""
        opening = f'unable to determine pull request provider for repository {repository_id}'
        if not remote_url:
            return (
                f'{opening}: it is not in the repository list, so its git host is '
                'unknown. Check that the repositories folder in Settings → Repositories still finds it.'
            )
        host = urlparse(remote_web_base_url(remote_url)).hostname or 'its remote'
        return (
            f'{opening}: {host} is not a git host kato recognises. If it runs GitHub '
            'or GitLab, set its API address in Settings → Git provider → GitHub or GitLab.'
        )

    def _resolved_pull_request_api_values(
        self,
        repository,
        provider: str,
    ) -> tuple[str, str]:
        defaults = self._provider_api_defaults.get(provider, {})
        provider_base_url = text_from_attr(repository, RepositoryFields.PROVIDER_BASE_URL)
        token = text_from_attr(repository, 'token')
        provider_base_url = provider_base_url or normalized_text(
            defaults.get(RepositoryFields.PROVIDER_BASE_URL, '')
        )
        token = token or normalized_text(defaults.get('token', ''))
        if provider_base_url:
            return provider_base_url, token
        return default_provider_base_url(
            provider,
            self._remote_for_addresses(repository),
        ), token

    def review_comment_bot_login(self, repository_id: str) -> str:
        """The bot's own login on the code-review platform for this repo.

        Used by the review-comment @-mention filter to tell a comment
        @-mentioning the bot from one @-mentioning a teammate. Resolved for
        whichever provider actually hosts the repo (GitHub / GitLab /
        Bitbucket), NOT Bitbucket-only — all three support PR review comments
        and route through the same path. Best-effort: an unknown repo yields
        ``''`` so the filter stays disabled for it rather than raising
        mid-scan.
        """
        try:
            repository = self.get_repository(repository_id)
            if repository is None:
                return ''
            # _resolved_review_bot_login -> _resolved_pull_request_provider
            # raises ValueError when the provider can't be determined; swallow
            # it too so an undeterminable repo just disables the filter.
            return self._resolved_review_bot_login(repository)
        except (ValueError, OSError):
            return ''

    def _resolved_review_bot_login(self, repository) -> str:
        """The bot's login on the code-review platform hosting this repo.

        Per provider: the Bitbucket username for Bitbucket repos, the
        GitHub / GitLab username (repo ``username`` attr, else the provider's
        configured default) for those. This is the identity the bot actually
        replies under on THAT host — which in a mixed deployment (e.g. YouTrack
        tickets, GitHub PRs) differs from the task-platform ``assignee``.
        """
        provider = self._resolved_pull_request_provider(repository)
        if provider == 'bitbucket':
            return self._resolved_bitbucket_username(repository)
        username = text_from_attr(repository, 'username')
        if username:
            return username
        return normalized_text(
            self._provider_api_defaults.get(provider, {}).get('username', ''),
        )

    def _resolved_bitbucket_username(self, repository) -> str:
        username = text_from_attr(repository, RepositoryFields.BITBUCKET_USERNAME) or text_from_attr(
            repository,
            'username',
        )
        if username:
            return username
        return normalized_text(self._provider_api_defaults.get('bitbucket', {}).get('username', ''))

    def _resolved_bitbucket_api_email(self, repository) -> str:
        api_email = text_from_attr(repository, RepositoryFields.BITBUCKET_API_EMAIL) or text_from_attr(
            repository,
            'api_email',
        )
        if api_email:
            return api_email
        return normalized_text(self._provider_api_defaults.get('bitbucket', {}).get('api_email', ''))

    def _validate_pull_request_api_values(
        self,
        repository_id: str,
        provider: str,
        provider_base_url: str,
        token: str,
        api_email: str = '',
    ) -> None:
        if not provider_base_url:
            raise PullRequestApiNotSetUp(
                f'missing pull request API base URL for repository {repository_id}; '
                f'set the API address in {git_host_settings_place(provider)}'
            )
        if token:
            if provider != 'bitbucket' or api_email:
                return
            raise PullRequestApiNotSetUp(_missing_bitbucket_email_message(repository_id))
        raise PullRequestApiNotSetUp(
            missing_pull_request_token_message(
                repository_id,
                provider,
                f'add {_with_article(provider_label(provider))} token in {git_host_settings_place(provider)}',
            )
        )

    @staticmethod
    def _apply_pull_request_api_values(
        repository,
        provider: str,
        provider_base_url: str,
        token: str,
        api_email: str = '',
    ) -> None:
        setattr(repository, 'provider', provider)
        setattr(repository, RepositoryFields.PROVIDER_BASE_URL, provider_base_url)
        setattr(repository, 'token', token)
        if provider == 'bitbucket':
            setattr(repository, RepositoryFields.BITBUCKET_API_EMAIL, api_email)

    def _pull_request_data_access(self, repository) -> PullRequestDataAccess:
        provider = self._resolved_pull_request_provider(repository)
        provider_base_url = text_from_attr(repository, RepositoryFields.PROVIDER_BASE_URL)
        owner, repo_slug = self._owner_and_repo_slug(repository)
        token = text_from_attr(repository, 'token')
        api_email = text_from_attr(repository, RepositoryFields.BITBUCKET_API_EMAIL)
        destination_branch = text_from_attr(repository, RepositoryFields.DESTINATION_BRANCH)
        missing = [label for label, value in (
            ('pull request API address', provider_base_url),
            ('owner', owner),
            ('repository name', repo_slug),
            ('token', token),
        ) if not value]
        if missing:
            raise PullRequestApiNotSetUp(self._incomplete_configuration_message(repository, missing, provider))
        if provider_base_url and 'bitbucket' in provider_base_url.lower() and not api_email:
            raise PullRequestApiNotSetUp(_missing_bitbucket_email_message(repository.id))
        config = OmegaConf.create(
            {
                'provider': provider,
                'base_url': provider_base_url,
                'token': token,
                'owner': owner,
                'repo_slug': repo_slug,
                'api_email': api_email,
                RepositoryFields.DESTINATION_BRANCH: destination_branch,
            }
        )
        client = RepositoryCoreLib(config, self._max_retries).pull_request
        return PullRequestDataAccess(config, client)

    def _owner_and_repo_slug(self, repository) -> tuple[str, str]:
        """The repository's owner and name on its git host: as the inventory
        has them, else both read off its configured remote. Never off the
        clone's ``.git/config``, which the agent can write."""
        owner = text_from_attr(repository, RepositoryFields.OWNER)
        repo_slug = text_from_attr(repository, RepositoryFields.REPO_SLUG)
        if owner and repo_slug:
            return owner, repo_slug
        _, remote_owner, remote_slug = parse_git_remote_url(self._remote_for_addresses(repository))
        if remote_owner and remote_slug:
            return remote_owner, remote_slug
        return owner, repo_slug

    @staticmethod
    def _incomplete_configuration_message(repository, missing: list[str], provider: str = '') -> str:
        """Which part is missing, and — for an owner or name — the remote kato
        read them from (any user and password left out). The bare "incomplete
        configuration" left the operator nothing to check."""
        message = (
            f'incomplete pull request configuration for repository {repository.id}: '
            f'no {", ".join(missing)}'
        )
        if provider and {'token', 'pull request API address'} & set(missing):
            message = f'{message}; set it in {git_host_settings_place(provider)}'
        if not {'owner', 'repository name'} & set(missing):
            return message
        remote_url = text_from_attr(repository, 'remote_url')
        if not remote_url:
            return f'{message}. It has no remote kato knows: check that Settings → Repositories finds it.'
        return f'{message}. kato could not read them from its remote {_without_credentials(remote_url)}.'

    def _review_url(self, repository, source_branch: str, destination_branch: str) -> str:
        return self._page_on_host(repository, lambda **where: review_url_for_remote(
            **where, source_branch=source_branch, destination_branch=destination_branch,
        ))

    def branch_pull_requests_url(self, repository, branch: str) -> str:
        """The host's page of ``branch``'s pull requests in ``repository``: where
        the header's pull-request list sends a repository the host's API did not
        answer for (Bitbucket's 429s outlast its wait). '' = no address known."""
        return self._page_on_host(repository, lambda **where: branch_pull_requests_url_for_remote(
            **where, branch=branch,
        ))

    def _page_on_host(self, repository, build) -> str:
        """A page on the repository's host: ``build(remote_url=, provider=,
        owner=, repo_slug=)`` on its real host (an SSH alias resolved), else on
        the configured web base. The ONE place both links find the host."""
        remote_url = self._remote_for_addresses(repository)
        provider = text_from_attr(repository, 'provider')
        owner = text_from_attr(repository, 'owner')
        repo_slug = text_from_attr(repository, 'repo_slug')

        if remote_url and provider and owner and repo_slug:
            return build(remote_url=remote_url, provider=provider, owner=owner, repo_slug=repo_slug)

        web_base_url = fallback_web_base_url(repository)
        if not web_base_url or not owner or not repo_slug:
            return ''
        provider = provider or provider_from_url_string(
            text_from_attr(repository, 'provider_base_url')
        )
        if provider:
            return build(
                remote_url=f'{web_base_url}/{owner}/{repo_slug}.git',
                provider=provider, owner=owner, repo_slug=repo_slug,
            )
        repository_path = f'{owner}/{repo_slug}'.strip('/')
        return f'{web_base_url}/{repository_path}'


def _without_credentials(remote_url: str) -> str:
    """A remote to show: an ``https://user:secret@host`` login left out."""
    return re.sub(r'(://)[^/@]*@', r'\1', remote_url)
