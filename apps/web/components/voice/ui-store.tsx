"use client";

import { createContext, useCallback, useContext, useMemo, useReducer, type ReactNode } from "react";

/**
 * Application UI state that agent actions are allowed to change. Each action
 * handler maps one registered action name onto one of these fields. Nothing
 * here executes anything: it is data the page components render.
 */

export interface ResultCard {
  cardId: string;
  title: string;
  body: string;
  findings: { claim: string; evidence?: string[] }[];
  citations: { source_id: string; locator?: string; title?: string }[];
  confidence?: number;
  taskId?: string;
  followUp?: string;
  at: number;
}

export interface Toast {
  id: number;
  level: "info" | "success" | "warning" | "error";
  title: string;
  message?: string;
}

interface UiState {
  cards: ResultCard[];
  componentProps: Record<string, Record<string, unknown>>;
  highlights: Record<string, { note?: string; until: number }>;
  modal: { modal: string; props: Record<string, unknown> } | null;
  forms: Record<string, { values: Record<string, string>; filledBy: Record<string, "agent" | "user"> }>;
  toasts: Toast[];
}

type Action =
  | { type: "card"; card: ResultCard }
  | { type: "dismissCard"; cardId: string }
  | { type: "component"; id: string; props: Record<string, unknown> }
  | { type: "highlight"; target: string; note?: string; until: number }
  | { type: "clearHighlight"; target: string }
  | { type: "modal"; modal: UiState["modal"] }
  | { type: "form"; formId: string; values: Record<string, string>; by: "agent" | "user" }
  | { type: "toast"; toast: Toast }
  | { type: "dismissToast"; id: number };

const initial: UiState = { cards: [], componentProps: {}, highlights: {}, modal: null, forms: {}, toasts: [] };

function reducer(state: UiState, action: Action): UiState {
  switch (action.type) {
    case "card":
      return { ...state, cards: [action.card, ...state.cards.filter((c) => c.cardId !== action.card.cardId)].slice(0, 8) };
    case "dismissCard":
      return { ...state, cards: state.cards.filter((c) => c.cardId !== action.cardId) };
    case "component":
      return { ...state, componentProps: { ...state.componentProps, [action.id]: { ...state.componentProps[action.id], ...action.props } } };
    case "highlight":
      return { ...state, highlights: { ...state.highlights, [action.target]: { note: action.note, until: action.until } } };
    case "clearHighlight": {
      const { [action.target]: _removed, ...rest } = state.highlights;
      return { ...state, highlights: rest };
    }
    case "modal":
      return { ...state, modal: action.modal };
    case "form": {
      const current = state.forms[action.formId] ?? { values: {}, filledBy: {} };
      const filledBy = { ...current.filledBy };
      for (const key of Object.keys(action.values)) filledBy[key] = action.by;
      return { ...state, forms: { ...state.forms, [action.formId]: { values: { ...current.values, ...action.values }, filledBy } } };
    }
    case "toast":
      return { ...state, toasts: [...state.toasts, action.toast].slice(-4) };
    case "dismissToast":
      return { ...state, toasts: state.toasts.filter((t) => t.id !== action.id) };
  }
}

interface UiApi {
  state: UiState;
  showCard: (card: ResultCard) => void;
  dismissCard: (cardId: string) => void;
  updateComponent: (id: string, props: Record<string, unknown>) => void;
  highlight: (target: string, note: string | undefined, durationMs: number) => void;
  openModal: (modal: string, props?: Record<string, unknown>) => void;
  closeModal: () => void;
  setForm: (formId: string, values: Record<string, string>, by: "agent" | "user") => void;
  toast: (toast: Omit<Toast, "id">) => void;
  dismissToast: (id: number) => void;
}

const UiContext = createContext<UiApi | null>(null);
let toastId = 0;

export function UiStoreProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reducer, initial);
  const highlight = useCallback((target: string, note: string | undefined, durationMs: number) => {
    dispatch({ type: "highlight", target, note, until: Date.now() + durationMs });
    window.setTimeout(() => dispatch({ type: "clearHighlight", target }), durationMs);
  }, []);
  const toast = useCallback((t: Omit<Toast, "id">) => {
    const id = ++toastId;
    dispatch({ type: "toast", toast: { ...t, id } });
    window.setTimeout(() => dispatch({ type: "dismissToast", id }), t.level === "error" ? 9000 : 5500);
  }, []);
  const api = useMemo<UiApi>(() => ({
    state,
    showCard: (card) => dispatch({ type: "card", card }),
    dismissCard: (cardId) => dispatch({ type: "dismissCard", cardId }),
    updateComponent: (id, props) => dispatch({ type: "component", id, props }),
    highlight,
    openModal: (modal, props = {}) => dispatch({ type: "modal", modal: { modal, props } }),
    closeModal: () => dispatch({ type: "modal", modal: null }),
    setForm: (formId, values, by) => dispatch({ type: "form", formId, values, by }),
    toast,
    dismissToast: (id) => dispatch({ type: "dismissToast", id }),
  }), [state, highlight, toast]);
  return <UiContext.Provider value={api}>{children}</UiContext.Provider>;
}

export function useUi(): UiApi {
  const value = useContext(UiContext);
  if (!value) throw new Error("useUi must be used inside <UiStoreProvider>.");
  return value;
}

export function useHighlighted(target: string): boolean {
  return Boolean(useUi().state.highlights[target]);
}
