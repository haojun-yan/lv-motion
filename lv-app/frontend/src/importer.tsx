import { useEffect, useRef, useState, type CSSProperties, type DragEvent, type KeyboardEvent } from 'react';
import { GripVertical, TriangleAlert, X } from 'lucide-react';
import { HelpTooltip } from './help';
import { PageBody, PageHeader } from './shell';
import {
  addImportFolder, getPairs, groupProblem, moveGroupFiles, dropGroupedFiles, reorderGroup,
  meshFileLocation, removeImportFolder,
  type Folder, type ImportDraft, type MeshInput, type Pair, type Surface,
} from './pairing';
import './import.css';
import { api } from './bridge';
import { chooseReference, unassignedReason } from './pairing';

type ImporterProps = {
  draft: ImportDraft | null;
  onDraft: (draft: ImportDraft | null) => void;
  onBack: () => void;
  onContinue: (folder: MeshInput, pairs: Pair[], reference: number, receipt: { fingerprint: string; space: string | null; warnings: string[]; unit: string }) => void;
};

const surfaceLabels: Record<Surface, string> = { endo: 'Endocardium', epi: 'Epicardium' };
const surfaceKeys = ['endo', 'epi'] as const;
type Group = Surface | 'unassigned';
type DraggedFile = { surface: Group; file: string };

function meshDisplay(folder: MeshInput, file: string) {
  const { name, label, token } = meshFileLocation(folder, file);
  const sourceNumber = folder.sources.length > 1
    ? folder.sources.findIndex(source => source.token === token) + 1
    : undefined;
  return {
    name,
    sourceNumber,
    description: sourceNumber === undefined ? name : `${name}, folder ${sourceNumber}`,
    title: `${label} / ${name}`,
  };
}

function SourceBadge({ number }: { number: number }) {
  return <span className="import-source-badge">
    <span className="sr-only">Folder </span><span aria-hidden="true">#</span>{number}
  </span>;
}

function MeshFileLabel({ file }: { file: ReturnType<typeof meshDisplay> }) {
  return <span className="import-file-label">
    <span className="import-filename">{file.name}</span>
    {file.sourceNumber !== undefined && <SourceBadge number={file.sourceNumber} />}
  </span>;
}

function GroupEditor({ draft, onDraft }: { draft: ImportDraft; onDraft: (draft: ImportDraft) => void }) {
  const [selected, setSelected] = useState<string[]>([]);
  const [dragged, setDragged] = useState<DraggedFile | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const [overGroup, setOverGroup] = useState<Group | null>(null);
  const { groups } = draft;
  const orderDigits = String(Math.max(groups.endo.length, groups.epi.length)).length;
  const displayFile = (file: string) => meshDisplay(draft.folder, file);
  const [liveMessage, setLiveMessage] = useState('');

  function toggle(file: string) {
    setSelected(previous => previous.includes(file) ? previous.filter(item => item !== file) : [...previous, file]);
  }

  function move(target: Group) {
    const next = moveGroupFiles(draft, selected, target);
    if (next === draft) return;
    onDraft(next);
    setSelected([]);
  }

  function reorder(surface: Surface, file: string, index: number) {
    const next = reorderGroup(draft, surface, file, index);
    if (next !== draft) {
      onDraft(next);
      setLiveMessage(`${displayFile(file).description} moved to position ${index + 1} in ${surfaceLabels[surface]}.`);
    }
  }

  function sortByKeyboard(event: KeyboardEvent<HTMLButtonElement>, surface: Surface, file: string, index: number) {
    const destinations: Record<string, number> = { ArrowUp: index - 1, ArrowDown: index + 1, Home: 0, End: groups[surface].length - 1 };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    reorder(surface, file, destinations[event.key]);
  }

  function clearDrag() {
    setDragged(null);
    setOver(null);
    setOverGroup(null);
  }

  function startDrag(event: DragEvent, surface: Group, file: string) {
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', file);
    setDragged({ surface, file });
  }

  function assignDrop(event: DragEvent, target: Group) {
    if (!dragged) return;
    event.preventDefault();
    const next = dropGroupedFiles(draft, dragged.file, selected, dragged.surface, target);
    const count = next.groups[target].length - groups[target].length;
    if (count) {
      onDraft(next);
      setSelected([]);
      const destination = target === 'unassigned' ? 'Unassigned Files' : surfaceLabels[target];
      setLiveMessage(`${count} ${count === 1 ? 'file' : 'files'} moved to ${destination}.`);
    }
    clearDrag();
  }

  function groupDropHandlers(target: Group) {
    const canDrop = dragged && dragged.surface !== target;
    return {
      onDragOver(event: DragEvent<HTMLElement>) {
        if (!canDrop) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        setOverGroup(target);
      },
      onDragLeave(event: DragEvent<HTMLElement>) {
        if (!(event.relatedTarget instanceof Node && event.currentTarget.contains(event.relatedTarget))) {
          setOverGroup(current => current === target ? null : current);
        }
      },
      onDrop(event: DragEvent<HTMLElement>) {
        if (canDrop) assignDrop(event, target);
      },
    };
  }

  function updateDropTarget(event: DragEvent, surface: Surface, file: string) {
    if (dragged?.surface === surface) {
      event.preventDefault();
      event.dataTransfer.dropEffect = 'move';
      setOver(file);
    }
  }

  function drop(event: DragEvent, surface: Surface, index: number) {
    if (dragged?.surface !== surface) return;
    event.preventDefault();
    event.stopPropagation();
    reorder(surface, dragged.file, index);
    clearDrag();
  }

  return <>
    {!groups.endo.length && !groups.epi.length && <div className="import-alert import-warning"><TriangleAlert aria-hidden="true" />No automatic matches</div>}
    <span id="import-keyboard-help" className="sr-only">Use the Up and Down arrow keys to reorder.</span>
    <p className="sr-only" role="status">{liveMessage}</p>
    <div className="import-groups" style={{ '--import-order-width': `${orderDigits + 1}ch` } as CSSProperties}>
      <section className={`import-group ${overGroup === 'unassigned' ? 'import-assign-target' : ''}`}
        aria-labelledby="unassigned-mesh-heading" {...groupDropHandlers('unassigned')}>
        <h2 id="unassigned-mesh-heading">Unassigned Files ({groups.unassigned.length})</h2>
        <ul className="import-group-files app-scroll" tabIndex={0}>
          {groups.unassigned.map(file => {
            const display = displayFile(file);
            return <li key={file} className={selected.includes(file) ? 'import-selected' : ''}>
              <HelpTooltip renderTarget={({ 'aria-describedby': descriptionId, ...target }) =>
                <label {...target} className="import-unassigned-file" draggable
                  onDragStart={event => startDrag(event, 'unassigned', file)} onDragEnd={clearDrag}>
                  <GripVertical className="import-drag-grip" size={16} aria-hidden="true" />
                  <input type="checkbox" aria-describedby={descriptionId} checked={selected.includes(file)} onChange={() => toggle(file)} />
                  <MeshFileLabel file={display} />
                </label>
              }>{display.title}<br />{unassignedReason(draft, file)}</HelpTooltip>
            </li>;
          })}
        </ul>
        <div className="import-group-actions">
          <span aria-live="polite">{selected.length} selected</span>
          {surfaceKeys.map(surface => <button key={surface} type="button"
            disabled={!selected.some(file => !groups[surface].includes(file))}
            onClick={() => move(surface)}>
            Assign to {surfaceLabels[surface]}
          </button>)}
          {selected.some(file => !groups.unassigned.includes(file)) &&
            <button type="button" onClick={() => move('unassigned')}>Move to Unassigned</button>}
        </div>
      </section>
      {surfaceKeys.map(surface => <section className={`import-group import-surface ${overGroup === surface ? 'import-assign-target' : ''}`}
        key={surface} aria-labelledby={`import-${surface}-heading`} {...groupDropHandlers(surface)}>
        <h2 id={`import-${surface}-heading`}>{surfaceLabels[surface]} ({groups[surface].length})</h2>
        <ol className="import-group-files app-scroll" tabIndex={0}>
          {groups[surface].map((file, index) => {
            const display = displayFile(file);
            return <li key={file}
              className={`import-order-file ${selected.includes(file) ? 'import-selected' : ''} ${over === file && dragged?.file !== file ? 'import-drop-target' : ''}`}
              onDragOver={event => updateDropTarget(event, surface, file)} onDrop={event => drop(event, surface, index)}>
              <button className="import-sort-handle" type="button" draggable
                aria-label={`Reorder ${display.description}, position ${index + 1}`} aria-describedby="import-keyboard-help"
                onKeyDown={event => sortByKeyboard(event, surface, file, index)}
                onDragStart={event => startDrag(event, surface, file)} onDragEnd={clearDrag}>
                <GripVertical size={17} aria-hidden="true" />
              </button>
              <span className="import-order-number" aria-hidden="true">{index + 1}.</span>
              <HelpTooltip renderTarget={target =>
                <button {...target} className="import-group-file-pick" type="button" draggable
                  onDragStart={event => startDrag(event, surface, file)} onDragEnd={clearDrag}
                  aria-pressed={selected.includes(file)} onClick={() => toggle(file)}>
                  <MeshFileLabel file={display} />
                </button>
              }>{display.title}</HelpTooltip>
            </li>;
          })}
          {!groups[surface].length && <li className="import-empty-list muted">Assign files to this surface</li>}
        </ol>
      </section>)}
    </div>
  </>;
}

export function Importer({ draft, onDraft, onBack, onContinue }: ImporterProps) {
  const [busy, setBusy] = useState(false);
  const [folderPath, setFolderPath] = useState<string | null>(null);
  const [error, setError] = useState('');
  const mounted = useRef(true);
  const currentDraft = useRef(draft);
  const sources = draft?.folder.sources ?? [];

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  useEffect(() => { currentDraft.current = draft; }, [draft]);

  function update(next: ImportDraft) {
    setError('');
    currentDraft.current = next;
    onDraft(next);
  }

  async function chooseFolder(path?: string) {
    setBusy(true);
    setError('');
    try {
      const result = await api<Folder | null>('folder', { kind: 'input', path });
      if (mounted.current && result && 'files' in result) {
        setFolderPath(null);
        update(addImportFolder(currentDraft.current, result));
      }
    } catch (cause) {
      if (mounted.current) setError(cause instanceof Error ? cause.message : 'The mesh folder could not be opened.');
    } finally {
      if (mounted.current) setBusy(false);
    }
  }

  const pairs = draft ? getPairs(draft) : null;
  const groupIssue = draft ? groupProblem(draft.groups) : null;
  const reference = draft?.reference ?? 0;
  async function validate() {
    if (!draft || !pairs || !reference) return;
    const snapshot = draft;
    setBusy(true); setError('');
    try {
      const receipt = await api<{ fingerprint: string; space: string | null; warnings: string[]; unit: string }>('validate', { folder: draft.folder, pairs, reference, unit: 'raw coordinate units' });
      if (mounted.current && currentDraft.current === snapshot) onContinue(draft.folder, pairs, reference, receipt);
    } catch (cause) {
      if (mounted.current) setError((cause as Error).message);
    } finally { if (mounted.current) setBusy(false); }
  }
  const unassigned = draft?.groups.unassigned.length ?? 0;
  const excludedNotice = unassigned === 1 ? 'The unassigned file will be left out.'
    : unassigned > 1 ? `${unassigned} unassigned files will be left out.` : '';

  return <main className="wizard-page import-page">
    <PageHeader title="Import Meshes" />
    <PageBody>
      <form className="import-folder-row" onSubmit={event => {event.preventDefault(); if (folderPath?.trim()) void chooseFolder(folderPath.trim())}}>
        <label htmlFor="import-folder"><strong>Mesh folders</strong></label>
        <input id="import-folder" value={folderPath ?? ''} onChange={event => setFolderPath(event.target.value)} placeholder={sources.length ? 'Enter another folder path' : 'Choose or enter a mesh folder'} />
        <div className="field">
          {folderPath !== null && <button type="submit" disabled={busy || !folderPath.trim()}>Use Folder</button>}
          <button type="button" onClick={() => void chooseFolder()} disabled={busy}>{busy ? 'Please wait…' : sources.length ? 'Add Folder' : 'Choose Folder'}</button>
        </div>
      </form>
      {!!sources.length && <ul className="import-source-list" aria-label="Selected mesh folders">
        {sources.map((source, index) => <li key={source.token}>
          <span className="import-source-path">
            {sources.length > 1 && <SourceBadge number={index + 1} />}
            <HelpTooltip renderTarget={target =>
              <span {...target} className="import-source-path-text" tabIndex={0}>{source.label}</span>
            }>{source.label}</HelpTooltip>
          </span>
          <small>{source.files.length} {source.files.length === 1 ? 'mesh' : 'meshes'}</small>
          <HelpTooltip renderTarget={target =>
            <button {...target} type="button" className="link" aria-label={`Remove folder ${source.label}`} disabled={busy}
              onClick={() => { if (draft) { setError(''); onDraft(removeImportFolder(draft, source.token)); } }}>
              <X aria-hidden="true" />
            </button>
          }>Remove folder</HelpTooltip>
        </li>)}
      </ul>}
      {error && <div className="import-alert import-error" role="alert"><TriangleAlert aria-hidden="true" />{error}</div>}

      {!draft?.folder.files.length ? (
        <p className="import-empty muted">{draft ? 'The selected folders contain no VTK meshes.' : 'Add one or more folders containing endocardial and epicardial meshes.'}</p>
      ) : <>
        <div className="import-tools">
          <p id="import-order-help">Select and drag a file up or down to reorder it. Matching row numbers form a pair.</p>
          <HelpTooltip renderTrigger={descriptionId =>
            <label className="field">Reference phase
              <select value={pairs ? reference : ''} disabled={!pairs} aria-describedby={descriptionId}
                onChange={event => update(chooseReference(draft, Number(event.target.value)))}>
                {!reference && <option value={0}>Choose reference pair</option>}{pairs ? pairs.map(row => <option key={row.phase} value={row.phase}>Phase {row.phase}</option>)
                  : <option value="">—</option>}
              </select>
            </label>}>
            LDDMM uses this phase’s meshes as the starting geometry. It deforms them to match each target phase, so the same vertices can be tracked throughout the cardiac cycle.
          </HelpTooltip>
        </div>
        <GroupEditor key={sources.map(source => source.token).join(',')} draft={draft} onDraft={update} />
      </>}
    </PageBody>
    <footer className="page-footer">
      <span aria-live="polite">{groupIssue ?? (draft && !reference ? 'Choose a reference pair. The previous pair has changed.' : excludedNotice)}</span>
      <div className="actions">
        <button type="button" onClick={onBack} disabled={busy}>Back</button>
        <button className="primary" type="button" disabled={busy || !pairs || !reference}
          onClick={() => void validate()}>{busy ? 'Please wait…' : 'Continue'}</button>
      </div>
    </footer>
  </main>;
}
