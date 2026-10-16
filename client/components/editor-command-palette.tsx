"use client";

import { useEffect, useRef, useState } from "react";
import { searchEditorCommands, type BoundEditorCommand } from "./editor-commands";

export function EditorCommandPalette({ commands, onClose }: { commands: BoundEditorCommand[]; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const results = searchEditorCommands(commands, query);
  useEffect(() => {
    const element = dialog.current;
    const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    element?.showModal();
    input.current?.focus();
    return () => {
      if (element?.open) element.close();
      if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true });
    };
  }, []);
  function execute(command: BoundEditorCommand) {
    if (!command.enabled) return;
    onClose();
    command.run();
  }
  return (
    <dialog ref={dialog} className="pcb-command-dialog" aria-labelledby="pcb-command-heading" onClose={onClose} onCancel={onClose} onClick={event => { if (event.target === dialog.current) onClose(); }} onKeyDown={event => {
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); onClose(); }
    }}>
      <div className="pcb-command-panel">
        <div className="pcb-command-heading">
          <h2 id="pcb-command-heading">Commands &amp; Shortcuts</h2>
          <button type="button" className="pcb-tool" onClick={onClose} aria-label="Close commands">Close</button>
        </div>
        <input
          ref={input}
          aria-label="Search commands"
          aria-controls="pcb-command-list"
          type="search"
          autoComplete="off"
          placeholder="Search commands…"
          value={query}
          onChange={event => setQuery(event.target.value)}
          onKeyDown={event => {
            if (event.key === "Enter") { event.preventDefault(); const first = results.find(command => command.enabled); if (first) execute(first); }
            else if (event.key === "ArrowDown") { event.preventDefault(); dialog.current?.querySelector<HTMLButtonElement>(".pcb-command-list button:not(:disabled)")?.focus(); }
          }}
        />
        <div id="pcb-command-list" className="pcb-command-list" aria-live="polite">
          {results.length ? results.map(command => (
            <button key={command.id} type="button" disabled={!command.enabled} onClick={() => execute(command)}>
              <span><small>{command.group}</small>{command.label}</span>
              {command.shortcut ? <kbd>{command.shortcut}</kbd> : null}
            </button>
          )) : <p>No matching commands.</p>}
        </div>
        <p className="pcb-command-hint">Ctrl/⌘ + K opens commands. Escape closes them.</p>
      </div>
    </dialog>
  );
}
