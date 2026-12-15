// App context: URL state, navigation, theme, meta. Pages read it, never touch window.location.
import { createContext, useContext } from "react";
import type { GraphNode, Meta, NodeAction, NodeKind, Page, Refs } from "./api/types";
import type { ThemeName } from "./components";

export type Params = Record<string, string>;

export interface Ctx {
  page: Page;
  params: Params; // URL params without page and data: the API params
  view: "shared" | "mine";
  meta: Meta;
  theme: ThemeName;
  nav: (page: Page, params?: Params) => void; // another page (keeps data=)
  // same page, merge params; push: a step Back returns from (graph focus), stay: no scroll to the top (a graph click)
  set: (patch: Record<string, string | null | undefined>, o?: { push?: boolean; stay?: boolean }) => void;
  inside?: boolean; // a page shown inside another (Access shows one part of the User / Role page, params.pane, as its own tab)
}

export const AppCtx = createContext<Ctx>(null as unknown as Ctx);
export const useApp = () => useContext(AppCtx);

/** API params of the page: the URL params plus view. */
// tfocus / afocus narrow one graph that asks on its own (a Privileges tab diagram, Activity): not the page's call
export const apiParams = (c: Ctx) => ({ ...c.params, tfocus: undefined, afocus: undefined, pane: undefined, asub: undefined, lsub: undefined, view: c.view }); // pane: every Access tab shares one fetch; asub / lsub: Activity's and Lineage's sub-tabs

const base = (id: string) => id.replace(/ \(user\)$/, "");

/** Page that shows `id`, from the kind the server sent in refs. */
export function openTarget(id: string, refs?: Refs | null, kind?: NodeKind): { page: Page; params: Params } {
  const k: NodeKind | undefined = kind ?? refs?.kinds[id]; // kind: the caller knows it (a privileges row is always an object)
  if (k === "user") return { page: "user", params: { name: base(id) } };
  if (k === "object" || (!k && refs?.types[id])) return { page: "object", params: { name: id } };
  if (!k && /\(user\)$/.test(id)) return { page: "user", params: { name: base(id) } };
  return { page: "role", params: { name: id } };
}

/** Handlers for graph and table clicks, shared by every page. */
export function useOpen(refs?: Refs | null) {
  const c = useApp();
  const open = (id: string, kind?: NodeKind) => { const t = openTarget(id, refs, kind); c.nav(t.page, t.params); };
  const action = (a: NodeAction | null) => {
    if (!a) return;
    if (a.kind === "page") c.nav(a.page, a.params);
    else if (a.kind === "drill") c.set({ schema: a.schema, otype: null });
    else if (a.kind === "otype") c.set({ otype: a.otype });
    else if (a.kind === "full") c.set({ full: "1" });
  };
  const node = (n: GraphNode) => action(n.action);
  return { open, action, node };
}
