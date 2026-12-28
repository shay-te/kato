import { repositoriesText } from '../utils/quickStart.js';

const MAX_NAMES = 3;

function repositoryList(ids) {
  return ids.length > MAX_NAMES ? repositoriesText(ids.length) : ids.join(', ');
}

export function cloneSummary(ids) {
  return `Cloned ${repositoryList(ids)}`;
}

export function addRepositoryReport(body) {
  const repos = body.repositories || [];
  const rejected = body.rejected || [];
  const sync = body.sync || {};
  const cloned = sync.added_repositories || [];
  const cloneFailures = sync.failed_repositories || [];
  const one = repos.length === 1;
  const ticketFailed = repos.filter((repo) => repo.ticket_tag?.status === 'failed');
  const ticketAdded = repos.filter((repo) => repo.ticket_tag?.status === 'added');
  const tagged = repos.filter((repo) => repo.tag_added).map((repo) => repo.repository_id);
  const alreadyTagged = repos.filter((repo) => !repo.tag_added).map((repo) => repo.repository_id);
  const lines = [];
  rejected.forEach((entry) => {
    lines.push(`✗ not added — ${entry.repository_id}: ${entry.error}`);
  });
  ticketFailed.forEach((repo) => {
    const why = repo.ticket_tag.error || 'the issue tracker refused it';
    lines.push(one ? `✗ ticket NOT tagged: ${why}` : `✗ ticket NOT tagged (${repo.repository_id}): ${why}`);
  });
  if (cloneFailures.length) {
    const errors = cloneFailures.map((entry) => `${entry.repository_id}: ${entry.error}`).join('; ');
    lines.push(`✗ clone failed: ${errors}`);
  }
  const clonedIds = new Set(cloned);
  const sameRepos = tagged.length === cloned.length && tagged.every((id) => clonedIds.has(id));
  if (tagged.length) {
    const action = sameRepos ? 'Added and cloned' : 'Added to task ·';
    lines.push(`${action} ${repositoryList(tagged)}`);
  }
  if (alreadyTagged.length) {
    lines.push(`Already on task · ${repositoryList(alreadyTagged)}`);
  }
  if (cloned.length && !sameRepos) {
    lines.push(cloneSummary(cloned));
  } else if (repos.length && !cloned.length && !cloneFailures.length) {
    lines.push('Already cloned');
  }
  if (repos.length && ticketAdded.length === repos.length) {
    lines.push('Ticket updated');
  } else if (ticketAdded.length) {
    lines.push(`Ticket updated for ${repositoryList(ticketAdded.map((repo) => repo.repository_id))}`);
  }
  [...new Set(
    repos.filter((repo) => repo.ticket_tag?.status === 'unsupported').map((repo) => repo.ticket_tag.error),
  )].forEach((why) => lines.push(`• ticket not tagged: ${why}`));
  return {
    lines,
    needsAttention: Boolean(ticketFailed.length || cloneFailures.length || rejected.length),
    nothingNew: !cloned.length && !tagged.length,
  };
}
