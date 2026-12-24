export default function AgentBackendTabStatus({ status }) {
  if (!status) { return null; }
  const { kind, label, title } = status;
  return <span className={`agent-backend-tab-status is-${kind}`} data-tip-title={label} data-tooltip={title}>{label}</span>;
}
