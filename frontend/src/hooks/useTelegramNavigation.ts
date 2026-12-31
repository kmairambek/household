import { useEffect } from "react";
import { isTelegram, telegram, telegramInsets } from "../telegram";

export function useTelegramNavigation({
  view,
  assistant,
  editing,
  closeEditor,
  closeAssistant,
}: {
  view: string;
  assistant: boolean;
  editing: boolean;
  closeEditor: () => void;
  closeAssistant: () => void;
}) {
  useEffect(() => {
    if (!isTelegram()) return;
    const app = telegram()!;
    app.ready();
    app.expand();
    telegramInsets();
    const back = () => {
      if (editing) {
        closeEditor();
        if (view.startsWith("record:")) window.history.back();
      } else if (assistant) closeAssistant();
      else window.history.back();
    };
    app.BackButton.onClick(back);
    if (view !== "home" || assistant || editing) app.BackButton.show();
    else app.BackButton.hide();
    const events = [
      "viewportChanged",
      "safeAreaChanged",
      "contentSafeAreaChanged",
    ];
    for (const event of events) app.onEvent(event, telegramInsets);
    return () => {
      app.BackButton.offClick(back);
      for (const event of events) app.offEvent(event, telegramInsets);
    };
  }, [view, assistant, editing, closeEditor, closeAssistant]);
}
