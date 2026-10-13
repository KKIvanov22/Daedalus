"use client";

import { useDeferredValue, useMemo, useState } from "react";

export type CatalogComponent = {
  id: string;
  generic_type: string;
  name?: string;
  category?: string;
  reference_prefix?: string;
  default_value?: string;
  family?: string | null;
  model?: string | null;
  description?: string | null;
  pins?: Array<{ number: string; name: string; aliases?: string[]; capabilities?: string[] }>;
};

type ComponentCatalogProps = {
  components: CatalogComponent[];
  selectedType: string;
  onSelect: (genericType: string) => void;
};

export function ComponentCatalog({ components, selectedType, onSelect }: ComponentCatalogProps) {
  const [query, setQuery] = useState("");
  const deferredQuery = useDeferredValue(query.trim().toLocaleLowerCase());
  const groups = useMemo(() => {
    const matching = components.filter((component) => {
      if (!deferredQuery) return true;
      return [component.name, component.generic_type, component.category, component.reference_prefix, component.family, component.model, component.description, ...(component.pins ?? []).flatMap((pin) => [pin.name, ...(pin.aliases ?? []), ...(pin.capabilities ?? [])])]
        .filter(Boolean)
        .some((value) => value!.toLocaleLowerCase().includes(deferredQuery));
    });
    return matching.reduce((grouped, component) => {
      const category = component.category ?? "General";
      const entries = grouped.get(category) ?? [];
      entries.push(component);
      grouped.set(category, entries);
      return grouped;
    }, new Map<string, CatalogComponent[]>());
  }, [components, deferredQuery]);

  return (
    <section className="pcb-component-catalog" aria-label="Built-in component catalog">
      <div className="pcb-catalog-heading">
        <h2>Components</h2>
        <span>{components.length} parts</span>
      </div>
      <label className="sr-only" htmlFor="component-catalog-search">Search components</label>
      <input
        id="component-catalog-search"
        name="component_search"
        type="search"
        autoComplete="off"
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Find a part, e.g. resistor…"
      />
      <div className="pcb-catalog-results">
        {[...groups.entries()].map(([category, entries]) => (
          <section key={category} className="pcb-catalog-category">
            <h3>{category}</h3>
            {entries.map((component) => {
              const selected = component.generic_type === selectedType;
              const label = component.name || component.generic_type;
              const pinCount = component.pins?.length;
              return (
                <button
                  className={selected ? "pcb-catalog-part active" : "pcb-catalog-part"}
                  key={component.id}
                  type="button"
                  aria-pressed={selected}
                  onClick={() => onSelect(component.generic_type)}
                  draggable
                  onDragStart={(event) => {
                    event.dataTransfer.setData("application/x-pcb-component", component.generic_type);
                    event.dataTransfer.effectAllowed = "copy";
                    onSelect(component.generic_type);
                  }}
                >
                  <strong>{label}</strong>
                  <span>{component.description || component.default_value || component.generic_type}</span>
                  <small>{component.reference_prefix || "U"} · {pinCount ?? "?"} pin{pinCount === 1 ? "" : "s"}</small>
                </button>
              );
            })}
          </section>
        ))}
        {groups.size === 0 ? <p className="pcb-catalog-empty">No matching components.</p> : null}
      </div>
    </section>
  );
}
