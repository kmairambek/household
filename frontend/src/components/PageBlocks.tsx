import { Block } from "./Data";
import { Rail } from "./Rail";
import type { ShownComponent } from "../personal";
import type { Mutate, State, Resource, TypeDef, RecordItem } from "../types";

export function PageBlocks({
  components,
  state,
  onEdit,
  onSaved,
}: {
  components: ShownComponent[];
  state: State;
  onEdit: (type: Resource<TypeDef>, record?: RecordItem) => void;
  onSaved: Mutate;
}) {
  const handled = new Set<string>();
  const block = (c: ShownComponent) => (
    <Block
      key={c.key}
      component={c}
      where={c.where}
      state={state}
      onEdit={onEdit}
      onSaved={onSaved}
    />
  );
  return (
    <div className="component-grid">
      {components.map((c) => {
        if (!c.rail) return block(c);
        if (handled.has(c.rail)) return null;
        handled.add(c.rail);
        return (
          <Rail key={c.rail} label={c.title}>
            {components.filter((item) => item.rail === c.rail).map(block)}
          </Rail>
        );
      })}
    </div>
  );
}
