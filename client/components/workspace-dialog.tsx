"use client";

import { useLayoutEffect, useRef, type MouseEvent, type ReactNode } from "react";

function isBackdrop(event: MouseEvent<HTMLDialogElement>) {
  if (event.target !== event.currentTarget) return false;
  const bounds = event.currentTarget.getBoundingClientRect();
  return event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom;
}

export function WorkspaceDialog({ children, id, labelledBy, busy = false, onDismiss }: {
  children: ReactNode;
  id?: string;
  labelledBy: string;
  busy?: boolean;
  onDismiss: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const pressedBackdrop = useRef(false);

  useLayoutEffect(() => {
    const element = dialog.current;
    if (!element) return;
    element.showModal();
    element.querySelector<HTMLElement>("[data-dialog-focus]")?.focus({ preventScroll: true });
    return () => { if (element.open) element.close(); };
  }, []);

  return (
    <dialog
      ref={dialog}
      id={id}
      className="dialog"
      aria-labelledby={labelledBy}
      onCancel={event => {
        event.preventDefault();
        if (!busy) onDismiss();
      }}
      onPointerDown={event => {
        pressedBackdrop.current = isBackdrop(event);
      }}
      onClick={event => {
        if (pressedBackdrop.current && isBackdrop(event) && !busy) onDismiss();
        pressedBackdrop.current = false;
      }}
      onKeyDown={event => {
        if (event.key !== "Tab") return;
        const controls = Array.from(event.currentTarget.querySelectorAll<HTMLElement>(
          "button, input, textarea, select, a[href], [tabindex]",
        )).filter(control => control.tabIndex >= 0 && !control.matches(":disabled") && control.getClientRects().length > 0);
        const edge = event.shiftKey ? controls.at(0) : controls.at(-1);
        const next = event.shiftKey ? controls.at(-1) : controls.at(0);
        if (edge && document.activeElement === edge) {
          event.preventDefault();
          next?.focus();
        }
      }}
    >
      {children}
    </dialog>
  );
}
