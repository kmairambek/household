import { useEffect, useRef } from "react";
import { isTelegram, telegram } from "../telegram";
type Action = {
  text: string;
  enabled: boolean;
  busy: boolean;
  priority: number;
  onClick: () => void;
};
const actions = new Map<symbol, Action>();
let detach: (() => void) | null = null;
function sync() {
  detach?.();
  detach = null;
  const button = telegram()?.MainButton;
  if (!button || !isTelegram()) return;
  const action = [...actions.values()].sort(
    (a, b) => b.priority - a.priority,
  )[0];
  if (!action) {
    button.hide();
    button.hideProgress?.();
    return;
  }
  button.setText?.(action.text);
  if (action.enabled) button.enable?.();
  else button.disable?.();
  if (action.busy) button.showProgress?.();
  else button.hideProgress?.();
  const click = () => {
    if (action.enabled && !action.busy) action.onClick();
  };
  button.onClick(click);
  button.show();
  detach = () => button.offClick(click);
}
export function useTelegramMainButton(action: Action & { visible: boolean }) {
  const key = useRef(Symbol());
  const click = useRef(action.onClick);
  click.current = action.onClick;
  useEffect(() => {
    const id = key.current;
    if (action.visible)
      actions.set(id, {
        text: action.text,
        enabled: action.enabled,
        busy: action.busy,
        priority: action.priority,
        onClick: () => click.current(),
      });
    else actions.delete(id);
    sync();
    return () => {
      actions.delete(id);
      sync();
    };
  }, [
    action.visible,
    action.text,
    action.enabled,
    action.busy,
    action.priority,
  ]);
}
