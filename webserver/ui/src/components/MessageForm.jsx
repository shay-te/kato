import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { backendLabel } from './AgentBackendChip.jsx';
import { isNativeReview } from '../constants/claudeCommands.js';
import { useAgentVersion } from '../hooks/useAgentVersion.js';
import { useFileSelection } from '../hooks/useFileSelection.js';
import { useTaskTree } from '../stores/taskCache/index.js';
import ComposerMentionMenu from './ComposerMentionMenu.jsx';
import { skillsStore, useSkills } from '../stores/skillsStore.js';
import {
  applySlash, chatSkills, detectSlashQuery, filterSlashItems, slashItems,
} from '../utils/slashMenu.js';
import {
  applyMention,
  detectMentionQuery,
  filterMentionFiles,
  flattenTreeFiles,
  referenceFor,
} from '../utils/composerMentions.js';
import {
  collectImageParts,
  IMAGE_REJECT_REASON,
  isInlineImage,
} from '../utils/imageAttachment.js';
import {
  looksLikeTextFile,
  readTextAttachment,
  formatTextAttachment,
  formatSavedAttachment,
  formatSavedFile,
  MAX_TEXT_ATTACHMENT_BYTES,
  TEXT_REJECT_REASON,
} from '../utils/textAttachment.js';
import { toast } from '../stores/toastStore.js';
import { readPromptHistory, rememberPrompt } from '../utils/promptHistory.js';
import { useAutoSizeTextarea } from '../hooks/useAutoSizeTextarea.js';
import { usePublishedHeight } from '../hooks/usePublishedHeight.js';
import { appendComposerFragment } from '../utils/chatComposerHelpers.js';
import {
  readDraft,
  writeDraft,
  readUltracode,
  writeUltracode,
} from '../utils/composerDraft.js';
import { readUltracodeByDefault } from '../utils/ultracodeDefaultPref.js';
import {
  readImageDraft,
  writeImageDraft,
  clearImageDraft,
} from '../utils/composerImageDraft.js';
import { fetchDraft, saveDraft, uploadAttachment } from '../api.js';
import ComposerActionsMenu from './ComposerActionsMenu.jsx';
import AgentMap from './AgentMap.jsx';
import ImagePreviewModal from './ImagePreviewModal.jsx';
import ComposerModeMenu from './ComposerModeMenu.jsx';
import ContextMeter from './ContextMeter.jsx';
import ChatCostDot from './ChatCostDot.jsx';

// Composer state (the textarea contents + attached images) lives
// INSIDE this component on purpose — typing should not re-render
// the rest of the UI tree. Earlier the value was lifted to App so
// every keystroke walked the entire tab list, the EventLog, the
// FilesTab tree, and the ChangesTab diff (with comment widgets).
// Multiply that by typing speed and the operator saw visible
// per-keystroke lag on busy tabs.
//
// Now App holds a ref to this component (forwarded via the ref
// arg) and reaches in imperatively when it needs to push a
// fragment ("paste this file path / repo:path snippet into the
// composer"). Typing stays local; appendFragment is rare; both
// paths stay correct without an O(tree) re-render.
//
// Draft text survives tab switches via localStorage keyed by
// ``taskId`` — see ``utils/composerDraft.js`` for the pure helpers.
// SessionDetail keys this component on ``activeTaskId``, so React
// unmounts it when the operator switches tabs and the in-memory
// ``value`` state is dropped. Persisting to localStorage on every
// keystroke lets the next mount (on tab return) read the in-progress
// draft back out — matches VS Code's per-tab draft behaviour.
// Submit / clear / mount-on-empty all wipe the key.
// The height of an EMPTY composer. Must equal ``#message-input``'s
// ``min-height`` in app.scss, or the box changes height on the first
// keystroke — empty is sized by this, typed is sized by scrollHeight with
// that CSS floor. Exported so ComposerCss.test.js can pin the two together.
export const SINGLE_LINE_TEXTAREA_HEIGHT = 'calc(1.4em + 16px)';

// Composer @-mention (workspace file picker) — closed state + dropdown cap so a
// huge repo never renders thousands of rows.
const MENTION_CLOSED = { active: false, query: '', start: -1, index: 0, kind: '' };
// The popup's two lists: files after ``@``, commands and skills after ``/``.
const MENTION_FILES = 'files';
const MENTION_SLASH = 'slash';
const MENTION_MENUS = {
  [MENTION_FILES]: {
    label: 'Workspace files',
    emptyText: 'No matching files',
    rowOf: (file) => ({
      key: `${file.repoId}/${file.relativePath}`, name: file.name, detail: file.relativePath, tag: file.repoId,
    }),
  },
  [MENTION_SLASH]: {
    label: 'Commands and skills',
    emptyText: 'No command or skill with that name. Add skills in Settings → Skills.',
    rowOf: (item) => ({ key: item.name, name: `/${item.name}`, detail: item.description, tag: item.kind }),
  },
};
const MENTION_LIMIT = 50;
const ULTRACODE_PREFIX = 'ultracode\n\n';

const MessageForm = forwardRef(function MessageForm({
  taskId,
  taskSummary,
  backgroundJobs,
  agentBackend = '',
  turnInFlight,
  onSubmit,
  disabled = false,
  disabledReason = '',
  availableModels = [],
  selectedModel = '',
  onModelChange,
  effortLevels = [],
  selectedEffort = '',
  effortDefault = '',
  onEffortChange,
  planAvailable = false,
  onOpenPlan,
  agentMode = '',
  onAgentModeChange,
  agentModeHeldBy = '',
  // Drop the ticket tag holding the mode, from the composer itself.
  onReleasePlanningHold,
  releasingPlanningHold = false,
  remoteControl = null,
  onRemoteControlChange,
  // The skills this chat's Claude listed at start (null = not started yet).
  agentSkills = null,
  contextUsage = null,
  onStartChatFromSummary = null,
  chatHandoffBusy = false,
  onStop,
  stopping = false,
}, ref) {
  // Lazy initializer reads the persisted draft once on mount.
  // SessionDetail keys this component on the active task, so this
  // hydrates correctly when the operator tabs back to the task.
  const [value, setValue] = useState(() => readDraft(taskId));
  // Shell-style prompt recall. ``-1`` means "not browsing history"; any
  // other index is a position in the newest-first list.
  const historyIndexRef = useRef(-1);
  // Attached images live in component state because the composer is the only
  // thing that reads / writes them. They're ALSO mirrored to IndexedDB
  // (composerImageDraft) per task — base64 image data is too big for
  // localStorage but fits IndexedDB — so a pasted/dropped image survives both
  // a tab switch and a full page reload, just like the text draft. Hydration
  // is async (IDB), so the initial state is empty and an effect fills it.
  const [attachments, setAttachments] = useState([]);
  // Which attachment the full-size preview is showing (null = closed). A 72px
  // tile cannot answer "is that the right screenshot?" — the operator has to
  // be able to open the thing they attached.
  const [previewIndex, setPreviewIndex] = useState(null);
  // ``imagesSettledRef`` means "the live attachments now own the draft" — set
  // true once the async hydrate has run OR the operator has touched
  // attachments (paste / remove / send / clear), whichever comes first. It does
  // double duty: (1) it gates the persist effect so the empty pre-hydrate state
  // can't wipe the stored draft, and (2) it makes a slow IndexedDB read that
  // resolves AFTER a send/clear refuse to re-apply (otherwise an in-flight read
  // would resurrect a just-sent image — the `length === 0` check alone can't
  // tell "cold" from "just emptied").
  const imagesSettledRef = useRef(false);
  // Server-side draft (text + images) at <workspace>/.kato-prompts.json is the
  // DURABLE backstop: localStorage/IndexedDB are per-browser and get wiped by
  // private mode / cleared data, so a refresh can still lose the prompt. The
  // server file survives a refresh, a different browser, and task switches.
  // ``draftEditedRef`` = the operator has edited this draft since mount (so a
  // slow server read must NOT clobber live text / a just-sent empty). ``draft
  // SyncReadyRef`` = safe to write to the server (the read resolved OR the
  // operator edited) — gates the save so the empty pre-hydrate state can't wipe
  // the stored draft.
  const draftEditedRef = useRef(false);
  const draftSyncReadyRef = useRef(false);
  const { pick, inputProps, dropProps, dragging } = useFileSelection(ingestFiles, disabled);
  // "ultracode" opt-in: kato has no such setting — it's a Claude Code
  // workflow-mode PROMPT KEYWORD. When on, we prepend it to the message so the
  // agent authors/runs multi-agent workflows (only takes effect if the spawned
  // Claude supports it). Off by default — it can trigger expensive fan-out.
  // Persisted per-task in localStorage (same idiom as the text draft) so the
  // toggle survives tab switches and page reloads.
  // Starting value: this task's explicit choice if it has one, otherwise the
  // Settings → Chat default. Read once at mount — the component is keyed by
  // task, and a later change to the default must not yank the chip out from
  // under a task the operator already decided on.
  const [ultracode, setUltracode] = useState(
    () => readUltracode(taskId, undefined, readUltracodeByDefault()),
  );
  // Only offer ultracode when the installed agent CLI actually supports
  // multi-agent workflows — otherwise the keyword is inert and the toggle
  // misleads. ``null`` (still loading) keeps it hidden until confirmed.
  const agentVersion = useAgentVersion(agentBackend);
  const supportsWorkflows = !!(agentVersion && agentVersion.supports_workflows);
  const textareaRef = useRef(null);
  const formRef = useRef(null);
  const pendingCaretRef = useRef(null);

  // @-mention file picker: typing "@" in the composer opens a dropdown of
  // workspace files. The tree is the SAME data the Files tab shows (cached in
  // the task store), so opening the picker never triggers a fetch; we just
  // flatten it to a file list once per tree change.
  const [mention, setMention] = useState(MENTION_CLOSED);
  const { trees } = useTaskTree(taskId);
  const mentionFiles = useMemo(() => flattenTreeFiles(trees), [trees]);
  const installedSkills = useSkills().skills;
  const skills = useMemo(() => chatSkills(agentSkills, installedSkills), [agentSkills, installedSkills]);
  const slashEntries = useMemo(() => slashItems(agentBackend, skills), [agentBackend, skills]);
  const mentionMatches = useMemo(() => {
    if (!mention.active) { return []; }
    return mention.kind === MENTION_SLASH
      ? filterSlashItems(slashEntries, mention.query)
      : filterMentionFiles(mentionFiles, mention.query, MENTION_LIMIT);
  }, [mention.active, mention.kind, mention.query, mentionFiles, slashEntries]);
  // Read once per message box: the ``/`` menu shows skills before Claude starts.
  useEffect(() => { if (!skillsStore.get().skills) { skillsStore.refresh(); } }, []);
  const mentionMenuOpen = mention.active && mentionMatches.length > 0;

  // "Live state now owns the draft." Set after any local mutation that
  // supersedes the server draft (clear, send, paste-images, remove-image):
  // blocks a slow in-flight hydrate read (issued at mount) from re-applying
  // a stale prompt over what the operator just did. Folded into one call so
  // the three refs can't drift out of sync across the (previously copy-pasted)
  // mutation sites.
  function markDraftSettled() {
    imagesSettledRef.current = true;
    draftEditedRef.current = true;
    draftSyncReadyRef.current = true;
  }

  // Auto-grow the textarea on every value change (typing, draft
  // hydration, fragment paste). The hook resets to a single-line
  // height when the draft is empty and returns the resize fn so the
  // caret-restoration effect below can call it imperatively.
  const autoResize = useAutoSizeTextarea(textareaRef, value, {
    emptyHeight: SINGLE_LINE_TEXTAREA_HEIGHT,
  });

  // Publish the composer's live height as ``--composer-h`` on the parent
  // (#session-detail) so #event-log reserves bottom room and the last
  // bubble / working indicator never slips behind the floating capsule.
  usePublishedHeight('--composer-h', formRef);

  useLayoutEffect(() => {
    const caret = pendingCaretRef.current;
    if (caret == null) { return; }
    pendingCaretRef.current = null;
    const el = textareaRef.current;
    if (!el) { return; }
    autoResize();
    try {
      el.focus({ preventScroll: true });
    } catch (_err) {
      el.focus();
    }
    el.setSelectionRange(caret, caret);
    el.scrollTop = el.scrollHeight;
  }, [value, attachments, autoResize]);

  // Mirror every text change into localStorage so the next mount
  // (on tab return) hydrates with the same in-progress draft.
  useEffect(() => {
    writeDraft(taskId, value);
  }, [taskId, value]);

  // Persist only a REAL toggle, never the mount value. Writing on mount
  // stamped the Settings default onto the task as though the operator had
  // chosen it, which quietly defeats the whole point of the default: the
  // task stops being "untouched", so later changing the default no longer
  // reaches it. The ref skips the first run for each task.
  const ultracodeMountedRef = useRef('');
  useEffect(() => {
    if (ultracodeMountedRef.current !== taskId) {
      ultracodeMountedRef.current = taskId;
      return;
    }
    writeUltracode(taskId, ultracode);
  }, [taskId, ultracode]);

  // Restore the draft from the SERVER on mount — the durable backstop for when
  // the browser caches were wiped (private mode, cleared data, a different
  // browser). Fill text/images ONLY where the composer is still empty (so a
  // browser-cache value wins), and never when the operator has already edited
  // this draft (so a slow read can't clobber live typing or a just-sent empty).
  useEffect(() => {
    let cancelled = false;
    fetchDraft(taskId).then((draft) => {
      if (cancelled) { return; }
      if (!draftEditedRef.current) {
        if (draft && draft.text) {
          setValue((current) => (current ? current : draft.text));
        }
        if (draft && Array.isArray(draft.images) && draft.images.length > 0) {
          setAttachments((current) => (current.length
            ? current
            : draft.images.map(imageAttachment)));
        }
      }
      draftSyncReadyRef.current = true;
    });
    return () => { cancelled = true; };
  }, [taskId]);

  // Mirror the draft to the server (debounced — text changes per keystroke),
  // once it's safe (the read resolved or the operator edited). On send/clear we
  // also write through immediately (below) so the server clears without waiting.
  useEffect(() => {
    if (!draftSyncReadyRef.current) { return undefined; }
    const timer = setTimeout(() => {
      saveDraft(taskId, { text: value, images: attachments.map((a) => a.part) });
    }, 500);
    return () => clearTimeout(timer);
  }, [taskId, value, attachments]);

  // Restore persisted image attachments (IndexedDB) on mount — survives tab
  // switch AND full reload. Rebuild each preview URL from its stored part so we
  // never persisted a throwaway object URL. If the operator already touched
  // attachments (incl. a send/clear) while this async read was in flight,
  // ``imagesSettledRef`` is already true and we DON'T clobber the live state.
  useEffect(() => {
    let cancelled = false;
    readImageDraft(taskId).then((parts) => {
      if (cancelled || imagesSettledRef.current) { return; }
      if (parts.length > 0) {
        setAttachments(parts.map(imageAttachment));
      }
      imagesSettledRef.current = true;
    });
    return () => { cancelled = true; };
  }, [taskId]);

  // Mirror attachment changes into IndexedDB, but only once the live state owns
  // the draft (see imagesSettledRef) so the pre-hydrate empty state can't wipe
  // a stored draft on a fresh mount.
  useEffect(() => {
    if (imagesSettledRef.current) {
      writeImageDraft(taskId, attachments.map((a) => a.part));
    }
  }, [taskId, attachments]);

  // Expose the imperative API App uses for "paste this fragment"
  // (file-tree clicks, Cmd+P picker results, diff right-click,
  // commit-id paste). Stable per-mount: the parent's
  // ``appendToInput`` callback never changes.
  useImperativeHandle(ref, () => ({
    appendFragment(fragment) {
      setValue((current) => {
        const next = appendComposerFragment(current, fragment);
        pendingCaretRef.current = next.length;
        return next;
      });
    },
    editQueued({ text = '', images }) {
      if (value || attachments.length) {
        toast.show({
          kind: 'warning',
          title: 'Message still queued',
          message: 'Send or clear your current draft before editing a queued message.',
        });
        return false;
      }
      markDraftSettled();
      pendingCaretRef.current = text.length;
      restoreComposer(text, (images || []).map(imageAttachment));
      return true;
    },
    clear() {
      markDraftSettled(); // live state owns the draft; block a late hydrate
      setValue('');
      setAttachments([]);
      writeDraft(taskId, '');
      clearImageDraft(taskId);
      saveDraft(taskId, { text: '', images: [] }); // clear the server draft now
    },
    getValue() { return value; },
  }), [taskId, value, attachments]);

  function restoreComposer(text, atts) {
    setValue(text);
    setAttachments(atts);
    writeDraft(taskId, text);
    writeImageDraft(taskId, atts.map((a) => a.part));
    saveDraft(taskId, { text, images: atts.map((a) => a.part) });
  }

  async function submit(event) {
    event.preventDefault();
    if (disabled) { return; }
    const trimmed = (value || '').trim();
    if (!trimmed && attachments.length === 0) { return; }
    // Prepend the ultracode keyword only when the toggle is on, the CLI
    // actually supports workflows, and there's text — so a stale localStorage
    // toggle never injects an inert keyword on an unsupported CLI.
    const outgoing = ultracode && supportsWorkflows && trimmed && !trimmed.startsWith(ULTRACODE_PREFIX) && !isNativeReview(trimmed)
      ? `${ULTRACODE_PREFIX}${trimmed}`
      : trimmed;
    // Clear the composer IMMEDIATELY: the message is already shown in the
    // chat, so it shouldn't linger in the input for the send round-trip.
    // Capture first so a failed send can restore it for retry.
    // markDraftSettled() blocks an in-flight mount hydrate (slow to resolve)
    // from re-applying the just-sent images.
    const sentText = value;
    const sentAttachments = attachments;
    // Recall history is written on SEND, not on every keystroke: the up
    // arrow should offer things the operator actually asked for, not
    // half-typed fragments. Recorded before the await so a send that
    // errors still leaves the prompt recallable.
    rememberPrompt(taskId, sentText);
    historyIndexRef.current = -1;
    markDraftSettled();
    setMention(MENTION_CLOSED);
    setValue('');
    setAttachments([]);
    writeDraft(taskId, '');
    clearImageDraft(taskId);
    saveDraft(taskId, { text: '', images: [] });

    let result;
    try {
      result = await onSubmit(outgoing, sentAttachments.map((a) => a.part));
    } catch (_err) {
      // Send threw — caller surfaced an error bubble. Bring the draft back.
      restoreComposer(sentText, sentAttachments);
      return;
    }
    // Explicit ``false`` = "send failed" without throw → restore for retry.
    // Anything else (undefined / true) is success; the composer stays cleared.
    if (result === false) { restoreComposer(sentText, sentAttachments); }
  }

  // Slash commands go to the session as-is: they are instructions to the
  // CLI, not prose, so they carry no attachments and skip the ultracode
  // prefix (which would turn `/compact` into unrecognised text). The draft
  // is left untouched — running /cost shouldn't cost you a half-written
  // message.
  // The menu's "Find a skill": as if ``/`` was typed at the start. Words already
  // there stay behind it, for the skill to work on.
  function browseSkills() {
    markDraftSettled(); // live state owns the draft; block a late hydrate
    const rest = value.trimStart();
    const next = rest && !rest.startsWith('/') ? `/ ${rest}` : rest || '/';
    const caret = /^\/[\w:.-]*/.exec(next)[0].length; // after a name already typed
    pendingCaretRef.current = caret;
    setValue(next);
    syncMention(next, caret);
    // The same text changes nothing, so the caret is placed here as well.
    textareaRef.current?.focus({ preventScroll: true });
    textareaRef.current?.setSelectionRange(caret, caret);
  }

  async function runCommand(command) {
    if (typeof onSubmit !== 'function' || disabled) { return; }
    try {
      await onSubmit(command, []);
    } catch (_err) {
      // Send threw — SessionDetail surfaced the error bubble. Nothing to
      // restore: the composer's own draft was never consumed.
    }
  }

  // While Claude is working the composer is in QUEUE mode: the
  // message is held and auto-sent by SessionDetail when the current
  // turn finishes (no mid-turn steering).
  const isQueueing = turnInFlight && !disabled;
  // Named from the ACTIVE backend. Hardcoding "Claude" told an operator
  // typing into the Codex tab that they were replying to Claude — the exact
  // ambiguity separate agent tabs exist to remove.
  const agentName = backendLabel(agentBackend) || 'the agent';
  // Remote Control is a Claude Code feature, so the row only exists on a
  // Claude tab — and only when the host says the installed CLI has it.
  // Offering it on the Codex tab would be a switch with nothing behind it.
  // ``null`` (not a disabled row) so the section disappears entirely.
  //
  // An UNKNOWN backend counts as Claude here, not as "not Claude": a
  // single-backend host leaves the tab id empty, and gating on an exact
  // ``'claude'`` match would hide the toggle on precisely the hosts that can
  // use it. The server's ``supported`` is the authority either way — it
  // resolves the task's real backend and probes the CLI.
  const remoteControlOption = (
    backendLabel(agentBackend) !== 'Claude' && agentBackend
      ? null
      : (remoteControl && remoteControl.supported ? remoteControl : null)
  );
  const placeholder = disabled
    ? disabledReason || 'Session is not live — chat resumes when kato re-spawns it.'
    : isQueueing
      ? `Queue another message… (sends when ${agentName} is free)`
      : `Reply to ${agentName}`;
  const submitClass = isQueueing ? 'is-queued' : '';
  const hasContent = (value || '').trim() || attachments.length > 0;
  // While Claude is working with NOTHING to send, the button has no job — it
  // sat there disabled. That is exactly the moment you want to interrupt, so
  // it becomes Stop instead. With text or attachments present it stays the
  // queue button: typing a follow-up must never turn into killing the turn.
  const showStop = Boolean(
    (stopping || (turnInFlight && !disabled)) && !hasContent && typeof onStop === 'function',
  );
  const stopTooltip = stopping
    ? `Stopping ${agentName}. The chat will be available again when the agent has stopped.`
    : `Stop ${agentName}. The turn ends where it is and the chat history is kept.`;
  const stopLabel = stopping ? `Stopping ${agentName}…` : `Stop ${agentName}`;
  const submitLabel = isQueueing ? 'Queue' : 'Send';
  let submitTitle;
  if (disabled) {
    submitTitle = disabledReason || 'Session is not live — chat resumes when kato re-spawns it.';
  } else if (turnInFlight) {
    submitTitle = `${agentName} is working — your message will be queued and sent when the turn finishes.`;
  } else {
    submitTitle = `Send your message to ${agentName} (or press Enter).`;
  }

  // Recompute the @-mention state from the live text + caret. Resets the
  // highlighted row to the top only when the query actually changes, so arrowing
  // through the menu (which doesn't change the text) keeps your place.
  function syncMention(text, caret) {
    const slash = detectSlashQuery(text, caret);
    const detected = slash.active ? slash : detectMentionQuery(text, caret);
    const kind = slash.active ? MENTION_SLASH : MENTION_FILES;
    // A skill added or updated elsewhere shows the next time ``/`` is typed.
    if (slash.active && mention.kind !== MENTION_SLASH) { skillsStore.refresh(); }
    setMention((prev) => {
      if (!detected.active) {
        return prev.active ? MENTION_CLOSED : prev;
      }
      if (prev.active && prev.query === detected.query && prev.start === detected.start
        && prev.kind === kind) {
        return prev;
      }
      return { active: true, query: detected.query, start: detected.start, index: 0, kind };
    });
  }

  function closeMention() {
    setMention((prev) => (prev.active ? MENTION_CLOSED : prev));
  }

  // Insert the picked file's repo-scoped reference in place of the "@query"
  // (same format as a Files-tab click), then restore the caret after it.
  // A command or skill replaces the "/query" the same way; it is not sent.
  function selectMention(item) {
    if (!item) { return; }
    const to = mention.start + 1 + mention.query.length;
    const next = mention.kind === MENTION_SLASH
      ? applySlash(value, mention.start, item.name)
      : applyMention(value, mention.start, to, referenceFor(item));
    markDraftSettled(); // live state owns the draft; block a late hydrate
    pendingCaretRef.current = next.caret;
    setValue(next.text);
    setMention(MENTION_CLOSED);
  }

  function handleChange(event) {
    // The operator is editing — a still-in-flight server read must not clobber
    // this, and the draft is now safe to write back to the server.
    draftEditedRef.current = true;
    draftSyncReadyRef.current = true;
    // Typing means the operator is composing, not browsing: the next Up
    // must start again from the newest entry.
    historyIndexRef.current = -1;
    setValue(event.target.value);
    syncMention(event.target.value, event.target.selectionStart);
  }
  function handleKeyDown(event) {
    // While the @-file picker is open it OWNS arrow/enter/tab/escape so they
    // navigate + pick instead of moving the caret or sending the message.
    if (mention.active && event.key === 'Escape') {
      event.preventDefault();
      closeMention();
      return;
    }
    // A command typed in full and still highlighted: Enter sends it. ``/review``
    // works in Claude too though only ``/code-review`` is listed there.
    const typedInFull = mention.kind === MENTION_SLASH
      && (mentionMatches[mention.index]?.name === mention.query
        || (mention.index === 0 && isNativeReview(`/${mention.query}`)));
    if (mentionMenuOpen && !(event.key === 'Enter' && typedInFull)) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const n = mentionMatches.length;
        const delta = event.key === 'ArrowDown' ? 1 : -1;
        setMention((m) => ({ ...m, index: (m.index + delta + n) % n }));
        return;
      }
      if (event.key === 'Enter' || event.key === 'Tab') {
        event.preventDefault();
        selectMention(mentionMatches[mention.index] || mentionMatches[0]);
        return;
      }
    }
    // Up arrow recalls previous prompts, but ONLY from an empty composer:
    // in a non-empty one the arrow has to keep moving the caret, or
    // editing a multi-line message becomes impossible. Once recall is
    // active, further Up/Down walk the list.
    if (event.key === 'ArrowUp' && (value === '' || historyIndexRef.current >= 0)) {
      const history = readPromptHistory(taskId);
      if (history.length) {
        event.preventDefault();
        const next = Math.min(historyIndexRef.current + 1, history.length - 1);
        historyIndexRef.current = next;
        setValue(history[next]);
        return;
      }
    }
    if (event.key === 'ArrowDown' && historyIndexRef.current >= 0) {
      event.preventDefault();
      const history = readPromptHistory(taskId);
      const next = historyIndexRef.current - 1;
      historyIndexRef.current = next;
      // Stepping past the newest entry returns to the empty composer the
      // operator started from, rather than sticking on the last prompt.
      setValue(next < 0 ? '' : (history[next] || ''));
      return;
    }
    if (event.key === 'Enter' && !event.shiftKey) {
      submit(event);
    }
  }

  async function handlePaste(event) {
    if (disabled) { return; }
    const items = Array.from(event.clipboardData?.items || []);
    const imageItems = items.filter((it) => it.type && it.type.startsWith('image/'));
    // A file copied in the file manager (a PDF, a spreadsheet) arrives as a
    // non-image FILE item: it goes the same way as a dropped one.
    const otherFiles = items
      .filter((it) => it.kind === 'file' && !(it.type && it.type.startsWith('image/')))
      .map((it) => (typeof it.getAsFile === 'function' ? it.getAsFile() : null))
      .filter(Boolean);
    if (imageItems.length === 0 && otherFiles.length === 0) { return; }
    // Stop the textarea from inserting a "filename"/blob placeholder
    // when the clipboard has both text and an image.
    event.preventDefault();
    if (imageItems.length > 0) { await ingestImages(imageItems); }
    if (otherFiles.length > 0) { await ingestFiles(otherFiles); }
  }

  // Route dropped / picked / pasted files: images the model can see become
  // thumbnails, text-based files (xml, json, yaml, plain/extensionless text…)
  // are inlined as a fenced block, and EVERY other file — a PDF, a
  // spreadsheet, a zip, an image past the cap — is saved into the task folder
  // and named in the message. It used to be refused ("Only PNG… supported"),
  // so a document could not be handed to the agent from the chat at all.
  async function ingestFiles(files) {
    const images = [];
    const textFiles = [];
    const documents = [];
    for (const file of files || []) {
      if (looksLikeTextFile(file)) { textFiles.push(file); }
      else if (isInlineImage(file)) { images.push(file); }
      else { documents.push(file); }
    }
    if (images.length > 0) { await ingestImages(images); }
    if (textFiles.length > 0) { await ingestTextFiles(textFiles); }
    if (documents.length > 0) { await saveDocuments(documents); }
  }

  async function saveDocuments(files) {
    const blocks = [];
    for (const file of files) {
      // eslint-disable-next-line no-await-in-loop
      const saved = await uploadAttachment(taskId, file);
      if (saved?.ok) {
        blocks.push(formatSavedFile(file.name, saved.path, saved.bytes));
      } else {
        toast.show({
          kind: 'error',
          title: 'File attachment failed',
          message: `${file.name} could not be saved: ${saved?.error || 'unknown error'}`,
          durationMs: 6000,
        });
      }
    }
    if (blocks.length > 0) {
      toast.show({
        kind: 'success',
        title: blocks.length === 1 ? 'File saved to the task folder' : `${blocks.length} files saved to the task folder`,
        message: 'Named in your message — the agent reads them from there.',
        durationMs: 5000,
      });
    }
    appendBlocks(blocks);
  }

  // Inline via the same fragment path as "Place in chat" — the live state
  // now owns the draft, so a still-in-flight hydrate can't clobber it.
  function appendBlocks(blocks) {
    if (blocks.length === 0) { return; }
    markDraftSettled();
    setValue((current) => {
      let next = current;
      for (const block of blocks) { next = appendComposerFragment(next, block); }
      pendingCaretRef.current = next.length;
      return next;
    });
  }

  async function ingestTextFiles(files) {
    const blocks = [];
    const binaries = [];
    for (const file of files) {
      // Too big to inline: save it into the task workspace and reference the
      // path. Truncating used to be the answer, which handed the agent a log
      // whose interesting part had been cut off — with only a toast to say so.
      if (file.size > MAX_TEXT_ATTACHMENT_BYTES) {
        // eslint-disable-next-line no-await-in-loop
        const saved = await uploadAttachment(taskId, file);
        if (saved?.ok) {
          blocks.push(formatSavedAttachment(file.name, saved.path, saved.bytes));
          toast.show({
            kind: 'success',
            title: 'Large file saved to the workspace',
            message: `${file.name} is on disk — the agent reads it from there, nothing was cut off.`,
            durationMs: 6000,
          });
        } else {
          toast.show({
            kind: 'error',
            title: 'File attachment failed',
            message: `${file.name} could not be saved: ${saved?.error || 'unknown error'}`,
            durationMs: 6000,
          });
        }
        continue;
      }
      // eslint-disable-next-line no-await-in-loop
      const { text, truncated, reason } = await readTextAttachment(file);
      if (text != null) {
        blocks.push(formatTextAttachment(file.name, text, { truncated }));
      } else if (reason === TEXT_REJECT_REASON.BINARY) {
        // Named like text, holds bytes: hand it over as a file instead.
        binaries.push(file);
      } else {
        toast.show({
          kind: 'error',
          title: 'File attachment rejected',
          message: _textRejectionMessage(reason, file.name),
          durationMs: 6000,
        });
      }
    }
    appendBlocks(blocks);
    if (binaries.length > 0) { await saveDocuments(binaries); }
  }

  async function ingestImages(items) {
    const { parts, rejections } = await collectImageParts(items, {
      existingCount: attachments.length,
    });
    if (parts.length > 0) {
      // The operator is actively attaching — the live state owns the draft, so
      // a still-in-flight hydrate read must not clobber it.
      markDraftSettled();
      const next = parts.map(imageAttachment);
      setAttachments((prev) => [...prev, ...next]);
    }
    for (const rejection of rejections) {
      toast.show({
        kind: rejection.reason === IMAGE_REJECT_REASON.UNSUPPORTED_TYPE ? 'warning' : 'error',
        title: 'Image attachment rejected',
        message: _rejectionMessage(rejection.reason),
        durationMs: 6000,
      });
    }
  }

  function removeAttachment(index) {
    markDraftSettled(); // live state owns the draft
    setAttachments((prev) => prev.filter((_, i) => i !== index));
    // Indices shift under a removal, so a still-open preview would jump to a
    // DIFFERENT image rather than the one the operator was looking at.
    setPreviewIndex(null);
  }

  // Resolved defensively: a hydrate or a send can empty the list while the
  // preview is open, and indexing a gone attachment would crash the composer.
  const previewAttachment = previewIndex == null
    ? null
    : (attachments[previewIndex] || null);
  const closePreview = useCallback(() => setPreviewIndex(null), []);
  const modelId = effectiveModelId(availableModels, selectedModel);
  const mapKey = `${taskId}:${agentBackend}`;

  return (
    <form
      ref={formRef}
      id="message-form"
      onSubmit={submit}
      {...dropProps}
      className={dragging ? 'is-drop-target' : ''}
    >
      {attachments.length > 0 && (
        <div className="message-attachments">
          {attachments.map((attachment, index) => (
            <div key={index} className="message-attachment">
              <button
                type="button"
                className="message-attachment-open"
                onClick={() => setPreviewIndex(index)}
                aria-label={`Preview image ${index + 1}`}
                data-tooltip="Click to preview"
              >
                <img src={attachment.previewUrl} alt="" />
              </button>
              <button
                type="button"
                className="message-attachment-remove"
                onClick={() => removeAttachment(index)}
                aria-label="Remove attachment"
                data-tooltip="Remove attachment"
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}
      <div className="composer-input-wrap">
        {mention.active && (
          <ComposerMentionMenu
            {...MENTION_MENUS[mention.kind]}
            items={mentionMatches}
            activeIndex={Math.min(mention.index, Math.max(0, mentionMatches.length - 1))}
            onSelect={selectMention}
            onHover={(index) => setMention((m) => ({ ...m, index }))}
          />
        )}
        <textarea
          ref={textareaRef}
          id="message-input"
          placeholder={placeholder}
          rows={1}
          data-tip-title="Message shortcuts"
          data-tooltip="Shift+Enter for newline. Type / for commands and skills, @ to tag a workspace file. Paste or drop images and files to attach."
          value={value || ''}
          disabled={disabled}
          onChange={handleChange}
          onKeyDown={handleKeyDown}
          onPaste={handlePaste}
          onBlur={closeMention}
        />
      </div>
      <div className="composer-toolbar">
        <div className="composer-toolbar-left">
          <button
            type="button"
            id="message-attach"
            className="tooltip-above tooltip-start"
            data-tooltip="Attach files — images (PNG/JPEG/GIF/WebP) show as thumbnails; text files (json, xml, yaml, logs, or any plain-text/extensionless file) are inlined into your message; any other file (PDF, spreadsheet, zip…) is saved in the task folder and named in your message. Paste, drop, or click to pick."
            disabled={disabled}
            onClick={pick}
            aria-label="Attach files"
          >
            <span aria-hidden="true">+</span>
          </button>
          <input {...inputProps} />
          <ComposerActionsMenu
            agentBackend={agentBackend}
            onRun={runCommand}
            disabled={disabled}
            models={availableModels}
            selectedModel={modelId}
            modelIsNonDefault={isNonDefaultModel(availableModels, selectedModel)}
            onModelChange={onModelChange}
            effortLevels={effortLevels}
            selectedEffort={effectiveEffort(effortLevels, selectedEffort, effortDefault)}
            onEffortChange={onEffortChange}
            remoteControl={remoteControlOption}
            onRemoteControlChange={onRemoteControlChange}
            skills={skills && skills.map((skill) => skill.name)}
            onBrowseSkills={browseSkills}
          />
          <AgentMap
            key={mapKey}
            taskId={taskId}
            taskSummary={taskSummary}
            backgroundJobs={backgroundJobs}
            agentName={agentName}
            usage={contextUsage}
            modelId={modelId}
            models={availableModels}
          />
        </div>
        <div className="composer-toolbar-right">
          <ChatCostDot usage={contextUsage} />
          <ContextMeter
            usage={contextUsage}
            onStartChatFromSummary={onStartChatFromSummary}
            handoffBusy={chatHandoffBusy}
            turnInFlight={turnInFlight}
          />
          <ComposerModeMenu
            mode={agentMode}
            onChange={onAgentModeChange}
            heldBy={agentModeHeldBy}
            onReleaseHold={onReleasePlanningHold}
            releasingHold={releasingPlanningHold}
            disabled={disabled}
            ultracode={ultracode}
            onUltracodeChange={setUltracode}
            supportsWorkflows={supportsWorkflows}
            planAvailable={planAvailable}
            onOpenPlan={onOpenPlan}
          />
          {showStop ? (
            <button
              type="button"
              className="message-send is-stop tooltip-above tooltip-end"
              data-tooltip={stopTooltip}
              aria-label={stopLabel}
              onClick={onStop}
              disabled={stopping}
            >
              <span aria-hidden="true">■</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={disabled || !hasContent}
              className={`message-send ${submitClass} tooltip-above tooltip-end`.trim()}
              data-tooltip={submitTitle}
              aria-label={submitLabel}
            >
              <span aria-hidden="true">{isQueueing ? '◴' : '↑'}</span>
            </button>
          )}
        </div>
      </div>
      {previewAttachment && (
        <ImagePreviewModal
          src={previewAttachment.previewUrl}
          title="Attachment preview"
          onClose={closePreview}
        />
      )}
    </form>
  );
});


export default MessageForm;


// Shared composer dropdown. The model picker and the effort picker
// are the same control with different options, so they render through
// one component — identical markup, identical ``.composer-select``
// styling (see app.scss). Keep the per-instance ``id`` for tests and
// value targeting; everything visual lives on the shared class.
// The model dropdown shows a concrete model, never an ambiguous "Default":
// with no per-task override we select the model the backend flags as the
// default (``default: true`` — the one spawn actually falls back to), so the
// operator always sees the model that will run rather than the word "Default".
function effectiveModelId(models, selected) {
  if (selected) {
    return selected;
  }
  const flagged = models.find((m) => m.default);
  return (flagged || models[0] || {}).id || '';
}


// Is the model that will actually run something OTHER than the configured
// default? The menu renders an override and a default identically, so the
// only way to know a task sat on a different tier was to remember picking
// it — one task ran ~18h on a gated model unnoticed, and the spend only
// surfaced days later on the usage page. Flagged, never blocked: choosing a
// different model is legitimate, it just must not be silent.
function isNonDefaultModel(models, selected) {
  const effective = effectiveModelId(models, selected);
  const configured = (models.find((m) => m.default) || {}).id || '';
  return Boolean(effective && configured && effective !== configured);
}


// The effort dropdown shows a concrete level, never an ambiguous "Auto":
// with no per-task override we select the backend's reported default (the
// level kato actually passes to --effort when the operator hasn't chosen
// one), falling back to the first advertised level. So the operator always
// sees the effort that will run rather than the word "Auto".
function effectiveEffort(levels, selected, fallback) {
  if (selected) {
    return selected;
  }
  if (fallback && levels.includes(fallback)) {
    return fallback;
  }
  return levels[0] || '';
}


function ComposerSelect({ id, value, onChange, tooltip, ariaLabel, children }) {
  return (
    <select
      id={id}
      className="composer-select tooltip-above tooltip-end"
      data-tooltip={tooltip}
      value={value}
      onChange={(e) => onChange && onChange(e.target.value)}
      aria-label={ariaLabel}
    >
      {children}
    </select>
  );
}


function imageAttachment(part) {
  return { part, previewUrl: `data:${part.media_type};base64,${part.data}` };
}


function _rejectionMessage(reason) {
  switch (reason) {
    case IMAGE_REJECT_REASON.UNSUPPORTED_TYPE:
      return 'Only PNG, JPEG, GIF, and WebP are supported.';
    case IMAGE_REJECT_REASON.TOO_LARGE:
      return 'Image is too large (max 5 MB per image).';
    case IMAGE_REJECT_REASON.TOO_MANY:
      return 'Max 10 images per message.';
    case IMAGE_REJECT_REASON.READ_FAILED:
      return 'Could not read the image.';
    default:
      return 'Image rejected.';
  }
}

function _textRejectionMessage(reason, name) {
  const label = name ? `"${name}"` : 'This file';
  switch (reason) {
    case TEXT_REJECT_REASON.EMPTY:
      return `${label} is empty.`;
    case TEXT_REJECT_REASON.READ_FAILED:
      return `Could not read ${label}.`;
    default:
      return `${label} could not be attached.`;
  }
}
