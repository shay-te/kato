export function groupSchemaFields(fields) {
  const groups = new Map();
  for (const field of fields || []) {
    const title = field.group || '';
    if (!groups.has(title)) { groups.set(title, []); }
    groups.get(title).push(field);
  }
  return groups;
}
