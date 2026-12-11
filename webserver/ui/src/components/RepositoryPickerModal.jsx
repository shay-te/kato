import { useMemo, useState } from 'react';
import { fetchInventoryRepositories } from '../api.js';
import { apiErrorMessage } from '../utils/apiError.js';
import { usePickerData } from '../hooks/usePickerData.js';
import SearchPickerModal from './SearchPickerModal.jsx';
import { BusyIcon } from './Icon.jsx';

// Pick one or more repositories from kato's inventory — every repo kato knows
// under the repository root (the dev folder). Searchable by id, owner or slug;
// the ones already chosen are left out. The ticks survive the search: filter,
// tick, filter again, tick more. What picking does is the caller's
// (``onPick(repos)``, the array in the order ticked): the Files tab adds them to
// the task, the plan split adds them to every task of the split.
export default function RepositoryPickerModal({
  ariaLabel,
  title,
  helpText,
  confirmLabel,
  busyLabel,
  alreadyAttachedIds = new Set(),
  allAttachedText,
  onPick,
  onClose,
}) {
  const [query, setQuery] = useState('');
  const [reloads, setReloads] = useState(0);
  const { data: repositories, loading, error } = usePickerData(async () => {
    const result = await fetchInventoryRepositories();
    if (!result.ok) { throw new Error(apiErrorMessage(result, 'failed to load repositories')); }
    return Array.isArray(result.body?.repositories) ? result.body.repositories : [];
  }, [reloads], []);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase().replaceAll('_', '-');
    const attached = new Set(
      Array.from(alreadyAttachedIds || []).map((id) => String(id).toLowerCase()),
    );
    return (repositories || []).filter((repo) => {
      const id = String(repo.id || '').toLowerCase();
      if (attached.has(id)) { return false; }
      if (!needle) { return true; }
      const haystack = [id, repo.owner, repo.repo_slug, repo.local_path]
        .join('\n').toLowerCase().replaceAll('_', '-');
      return haystack.includes(needle);
    });
  }, [repositories, query, alreadyAttachedIds]);

  function reloadRepositories() {
    setReloads((previous) => previous + 1);
  }

  const reloadButton = (
    <button
      type="button"
      className="adopt-session-cancel search-picker-reload"
      disabled={loading}
      onClick={reloadRepositories}
      data-tooltip="Scan the configured repositories folder again for Git checkouts."
    >
      <BusyIcon busy={loading} idle="refresh" />
      Reload repositories
    </button>
  );
  const loadingText = reloads ? 'Reloading repositories…' : 'Loading repositories…';

  return (
    <SearchPickerModal
      ariaLabel={ariaLabel}
      title={title}
      onClose={onClose}
      helpText={helpText}
      searchPlaceholder="Search by id, owner, or slug…"
      searchAction={reloadButton}
      query={query}
      onQueryChange={setQuery}
      items={filtered}
      loading={loading}
      error={error}
      loadingText={loadingText}
      emptyText={repositories.length === 0 ? 'No repositories configured in kato.' : allAttachedText}
      getItemId={(repo) => repo.id}
      confirmLabel={confirmLabel}
      busyLabel={busyLabel}
      onConfirm={onPick}
      multiple
      renderRow={(repo) => (
        <>
          <div className="adopt-session-row-top">
            <span className="adopt-session-cwd">{repo.id}</span>
            <span className="adopt-session-meta">
              {repo.owner && repo.repo_slug
                ? `${repo.owner}/${repo.repo_slug}`
                : (repo.owner || repo.repo_slug || '')}
            </span>
          </div>
          {repo.local_path && (
            <div className="adopt-session-preview">{repo.local_path}</div>
          )}
        </>
      )}
    />
  );
}
