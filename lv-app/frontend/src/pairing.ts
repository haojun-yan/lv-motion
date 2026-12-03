export type Folder = { token: string; label: string; files: string[] };
type MeshSource = Folder & { prefix: string };
export type MeshInput = { sources: MeshSource[]; files: string[] };
export type Surface = 'endo' | 'epi';
export type Pair = { phase: number; t: number; endo: string; epi: string };
type Group = Surface | 'unassigned';
type PairRow = {
  matchKey: string;
  endo: string | null;
  epi: string | null;
};
type Groups = Record<Group, string[]>;
export type ImportDraft = {
  folder: MeshInput;
  rows: PairRow[];
  groups: Groups;
  reference: number;
  referenceFiles?: [string, string];
};

const surfaces = ['endo', 'epi'] as const;
const groups = ['unassigned', ...surfaces] as const;
const surfaceName = '(?:endocardium|epicardium|endo|epi|wt)';
const surfacePattern = new RegExp(`(?:^|[^a-z0-9])(${surfaceName})(?=\\d|[^a-z0-9]|$)`, 'gi');
const indexAfter = new RegExp(`(?:^|[^a-z0-9])${surfaceName}[_. -]*(\\d+)(?=[^a-z0-9]|$)`, 'i');
const indexBefore = new RegExp(`(?:^|[^a-z0-9])(\\d+)[_. -]+${surfaceName}(?=[^a-z0-9]|$)`, 'i');
const ctaLabel = /(?:^|[^a-z0-9])cta[_. -]*(\d+)(?=[^a-z0-9]|$)/i;

function filenameOf(file: string) {
  return file.slice(file.indexOf('/') + 1);
}

function makeMeshInput(sources: MeshSource[]): MeshInput {
  return {
    sources,
    files: sources.flatMap(source => source.files.map(name => source.prefix + name)),
  };
}

export function meshFileLocation(input: MeshInput, file: string) {
  const name = filenameOf(file);
  const prefix = file.slice(0, file.length - name.length);
  const source = input.sources.find(folder => folder.prefix === prefix && folder.files.includes(name));
  if (!source) throw new Error(`Mesh "${name}" is no longer in the selected folders.`);
  return { token: source.token, name, label: source.label };
}

function meshName(file: string) {
  const name = filenameOf(file);
  const stem = name.replace(/\.[^.]+$/, '');
  const sides = new Set([...stem.matchAll(surfacePattern)].map(match =>
    match[1].toLowerCase().startsWith('epi') ? 'epi' as const : 'endo' as const,
  ));
  const [surface] = sides;
  if (sides.size !== 1) return null;

  const cta = stem.match(ctaLabel);
  const match = cta ?? stem.match(indexAfter) ?? stem.match(indexBefore);
  if (!match) return null;
  const index = Number(match[1]);
  if (!Number.isSafeInteger(index) || (cta && index > 100)) return null;
  return { surface, index, cta: Boolean(cta) };
}

function buildGroups(files: string[], rows: PairRow[]): Groups {
  const complete = rows.filter(row => row.endo && row.epi);
  const endo = complete.map(row => row.endo!);
  const epi = complete.map(row => row.epi!);
  const assigned = new Set([...endo, ...epi]);
  return {
    endo, epi,
    unassigned: files.filter(file => !assigned.has(file)),
  };
}

export function createImportDraft(folder: Folder): ImportDraft {
  const matched = matchInput(makeMeshInput([{ ...folder, prefix: '' }]));
  return { ...matched, ...referenceState(matched, matched.groups) };
}

function matchInput(folder: MeshInput): ImportDraft {
  const byIndex = new Map<string, { index: number; cta: boolean; candidates: Record<Surface, string[]> }>();
  for (const file of folder.files) {
    const match = meshName(file);
    if (!match) continue;
    const key = `${match.cta ? 'cta' : 'index'}-${match.index}`;
    let row = byIndex.get(key);
    if (!row) {
      row = { index: match.index, cta: match.cta, candidates: { endo: [], epi: [] } };
      byIndex.set(key, row);
    }
    row.candidates[match.surface].push(file);
  }
  const rows: PairRow[] = [...byIndex.entries()]
    .sort(([, a], [, b]) => a.index - b.index || Number(b.cta) - Number(a.cta))
    .map(([matchKey, { candidates }]) => ({
      matchKey,
      endo: candidates.endo.length === 1 ? candidates.endo[0] : null,
      epi: candidates.epi.length === 1 ? candidates.epi[0] : null,
    }));
  return {
    folder,
    rows,
    groups: buildGroups(folder.files, rows),
    reference: 1,
  };
}

function folderIdentity(label: string) {
  return /^[A-Za-z]:[\\/]|^\\\\/.test(label) ? label.replaceAll('/', '\\').toLowerCase() : label;
}

export function addImportFolder(draft: ImportDraft | null, folder: Folder): ImportDraft {
  if (draft?.folder.sources.some(source => folderIdentity(source.label) === folderIdentity(folder.label))) {
    throw new Error('That mesh folder has already been added.');
  }
  if (!folder.files.length) throw new Error('The selected folder contains no VTK meshes.');
  if (!draft) return createImportDraft(folder);
  return updateSources(draft, [...draft.folder.sources, { ...folder, prefix: `${folder.token}/` }]);
}

export function removeImportFolder(draft: ImportDraft, token: string): ImportDraft | null {
  const sources = draft.folder.sources.filter(source => source.token !== token);
  return sources.length ? updateSources(draft, sources) : null;
}

function updateSources(draft: ImportDraft, sources: MeshSource[]): ImportDraft {
  const folder = makeMeshInput(sources);
  const matched = matchInput(folder);
  const available = new Set(folder.files);
  const baseline = buildGroups(draft.folder.files, draft.rows);
  const editedGroups = surfaces.some(surface =>
    draft.groups[surface].length !== baseline[surface].length ||
    draft.groups[surface].some((file, index) => file !== baseline[surface][index]));
  if (editedGroups) {
    const previousFiles = new Set(draft.folder.files);
    const endo = [...draft.groups.endo.filter(file => available.has(file)), ...matched.groups.endo.filter(file => !previousFiles.has(file))];
    const epi = [...draft.groups.epi.filter(file => available.has(file)), ...matched.groups.epi.filter(file => !previousFiles.has(file))];
    const assigned = new Set([...endo, ...epi]);
    const groups = { endo, epi, unassigned: folder.files.filter(file => !assigned.has(file)) };
    return {
      ...matched,
      groups,
      ...referenceState(draft, groups),
    };
  }

  return { ...matched, ...referenceState(draft, matched.groups) };
}

export function chooseReference(draft: ImportDraft, phase: number): ImportDraft {
  return { ...draft, reference: phase, referenceFiles: [draft.groups.endo[phase - 1], draft.groups.epi[phase - 1]] };
}

export function unassignedReason(draft: ImportDraft, file: string) {
  const match = meshName(file);
  if (!match) return 'Surface or phase could not be identified from the filename.';
  const alternatives = draft.folder.files.filter(f => {
    const other = meshName(f);
    return other?.surface === match.surface && other.index === match.index && other.cta === match.cta;
  });
  if (alternatives.length > 1) return 'Multiple files match this surface and phase.';
  const opposite = draft.folder.files.filter(f => {
    const other = meshName(f);
    return other && other.surface !== match.surface && other.index === match.index && other.cta === match.cta;
  });
  if (!opposite.length) return 'Missing the opposite surface for this phase.';
  if (opposite.length > 1) return 'Multiple files match the opposite surface for this phase.';
  return 'Available for manual assignment.';
}

function referenceState(draft: ImportDraft, groups: Groups): Pick<ImportDraft, 'reference' | 'referenceFiles'> {
  const files = draft.referenceFiles;
  if (!files) {
    const first: [string, string] | undefined = groups.endo[0] && groups.epi[0] ? [groups.endo[0], groups.epi[0]] : undefined;
    return { reference: 1, referenceFiles: first };
  }
  const index = groups.endo.indexOf(files[0]);
  return { referenceFiles: files, reference: index >= 0 && index === groups.epi.indexOf(files[1]) ? index + 1 : 0 };
}

export function moveGroupFiles(draft: ImportDraft, selected: string[], target: Group): ImportDraft {
  const selection = new Set(selected);
  const moved = groups.filter(group => group !== target).flatMap(group => draft.groups[group].filter(file => selection.has(file)));
  if (!moved.length) return draft;
  const moving = new Set(moved);
  const next: Groups = { ...draft.groups };
  for (const group of groups) {
    next[group] = group === target ? [...next[group], ...moved] : next[group].filter(file => !moving.has(file));
  }
  return { ...draft, groups: next, ...referenceState(draft, next) };
}

export function dropGroupedFiles(draft: ImportDraft, file: string, selection: string[], source: Group, target: Group): ImportDraft {
  const sourceFiles = draft.groups[source];
  if (source === target || !sourceFiles.includes(file)) return draft;
  const files = selection.includes(file) ? sourceFiles.filter(name => selection.includes(name)) : [file];
  return moveGroupFiles(draft, files, target);
}

export function reorderGroup(draft: ImportDraft, surface: Surface, file: string, to: number): ImportDraft {
  const order = [...draft.groups[surface]];
  const from = order.indexOf(file);
  if (from < 0 || !Number.isInteger(to) || to < 0 || to >= order.length || to === from) return draft;
  order.splice(from, 1);
  order.splice(to, 0, file);
  const next = { ...draft.groups, [surface]: order };
  return { ...draft, groups: next, ...referenceState(draft, next) };
}

export function groupProblem({ endo, epi }: Groups): string | null {
  if (endo.length !== epi.length) return 'Assign the same number of files to both surfaces.';
  if (endo.length < 2) return 'At least two paired phases are required.';
  return phaseTiming(endo.map((file, i) => ({ endo: file, epi: epi[i] }))).error ?? null;
}

export function phaseTiming(rows: readonly Pick<Pair, 'endo' | 'epi'>[]): {
  source: 'cta' | 'uniform'; times: number[]; error?: string
} {
  const labels = rows.map(({ endo, epi }) => [endo, epi].map(file => filenameOf(file).match(ctaLabel)?.[1]));
  if (labels.every(row => row.every(label => label === undefined))) {
    return { source: 'uniform', times: rows.map((_, i) => i / rows.length) };
  }
  const invalid = (error: string) => ({ source: 'cta' as const, times: [], error });
  const times: number[] = [];
  const seen = new Set<number>();
  for (const [i, [inner, outer]] of labels.entries()) {
    const row = `Phase ${i + 1}`;
    if (inner === undefined || outer === undefined) return invalid(`${row} has a missing CTA phase label. Check the paired filenames.`);
    if (Number(inner) > 100 || Number(outer) > 100) return invalid(`${row}: CTA phase labels must be between 0 and 100.`);
    if (Number(inner) !== Number(outer)) return invalid(`${row}: endocardial and epicardial CTA labels must match.`);
    const time = (Number(inner) % 100) / 100;
    if (seen.has(time)) return invalid(`${row} has a duplicate CTA phase. Keep only one pair for each phase, including 0% and 100%.`);
    seen.add(time);
    times.push(time);
  }
  return { source: 'cta', times };
}

export function getPairs(draft: ImportDraft): Pair[] | null {
  if (draft.groups.endo.length < 2 || draft.groups.endo.length !== draft.groups.epi.length) return null;
  const rows = draft.groups.endo.map((endo, index) => ({ phase: index + 1, endo, epi: draft.groups.epi[index] }));
  const timing = phaseTiming(rows);
  return timing.error ? null : rows.map((row, index) => ({ ...row, t: timing.times[index] }));
}
