"use client";

import { forwardRef, useCallback, useImperativeHandle, useRef, useState, type ReactNode } from "react";
import type { AppAssistant, AppPrompt } from "@/lib/api";
import { uploadChatAttachment } from "@/lib/chat-api";
import type { ChatAttachment, WidgetAction } from "@/lib/chat-protocol";
import type { ChatSession, ChatSnapshot } from "@/lib/chat-session";
import { ChatComposer, ATTACHMENT_ACCEPT, ATTACHMENT_MAX_BYTES, ATTACHMENT_MAX_COUNT, type ComposerAttachment } from "./ChatComposer";
import { ChatHistory } from "./ChatHistory";
import { ChatThread } from "./ChatThread";

export type ChatPanelHandle = {
  prefill: (text: string) => void;
  focus: () => void;
};

type Props = Readonly<{
  session: ChatSession;
  chat: ChatSnapshot;
  greeting: string;
  prompts: AppPrompt[];
  placeholder: string;
  assistants: AppAssistant[];
  assistantId: string | undefined;
  onPickAssistant: (id: string) => void;
  onWidgetAction: (itemId: string, action: WidgetAction) => void;
  historyOpen: boolean;
  onCloseHistory: () => void;
  voice: ReactNode;
  disclaimer: string;
  result?: ReactNode;
  context?: ReactNode;
}>;

type Upload = ComposerAttachment & { record?: ChatAttachment };

/** The chat column body: transcript, composer and history, on one ChatSession. */
export const ChatPanel = forwardRef<ChatPanelHandle, Props>(function ChatPanel(
  {
    session, chat, greeting, prompts, placeholder, assistants, assistantId, onPickAssistant, onWidgetAction,
    historyOpen, onCloseHistory, voice, disclaimer, result, context,
  },
  ref,
) {
  const [text, setText] = useState("");
  const [uploads, setUploads] = useState<Upload[]>([]);
  const textareaRef = useRef<HTMLTextAreaElement>(null);

  const focus = useCallback(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.focus();
    el.setSelectionRange(el.value.length, el.value.length);
  }, []);

  useImperativeHandle(ref, () => ({
    prefill: (value: string) => {
      setText(value);
      requestAnimationFrame(focus);
    },
    focus,
  }), [focus]);

  const patchUpload = (key: string, patch: Partial<Upload>) =>
    setUploads((list) => list.map((u) => (u.key === key ? { ...u, ...patch } : u)));

  const attach = (files: File[]) => {
    const room = ATTACHMENT_MAX_COUNT - uploads.length;
    for (const [index, file] of files.entries()) {
      const key = `${Date.now()}-${index}-${file.name}`;
      const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
      const problem =
        index >= room
          ? `at most ${ATTACHMENT_MAX_COUNT} files`
          : !ATTACHMENT_ACCEPT.includes(ext)
            ? "this file type isn't supported"
            : file.size > ATTACHMENT_MAX_BYTES
              ? "larger than 200 MB"
              : null;
      if (problem) {
        setUploads((list) => [...list, { key, name: file.name, status: "error", error: problem }]);
        continue;
      }
      setUploads((list) => [...list, { key, name: file.name, status: "uploading" }]);
      uploadChatAttachment(file).then(
        (record) => patchUpload(key, { status: "ready", record }),
        (error: unknown) =>
          patchUpload(key, { status: "error", error: error instanceof Error && error.message ? error.message : "upload failed" }),
      );
    }
  };

  const removeUpload = (key: string) => {
    const upload = uploads.find((u) => u.key === key);
    if (upload?.record) session.discardAttachment(upload.record.id);
    setUploads((list) => list.filter((u) => u.key !== key));
  };

  const send = () => {
    const attachments = uploads.flatMap((u) => (u.status === "ready" && u.record ? [u.record] : []));
    if (!text.trim() && attachments.length === 0) return;
    void session.send(text, { model: assistantId, attachments });
    setText("");
    setUploads([]);
  };

  return (
    <div className="relative flex h-full min-h-0 flex-col">
      <div className="min-h-0 flex-1">
        <ChatThread
          chat={chat}
          greeting={greeting}
          prompts={prompts}
          onPrompt={(prompt) => void session.send(prompt, { model: assistantId })}
          onWidgetAction={onWidgetAction}
          onRetry={() => void session.retry()}
          onRate={(itemId, kind) => void session.rate(itemId, kind)}
          onDismissError={() => session.dismissError()}
        />
      </div>
      {result}
      <ChatComposer
        context={context}
        text={text}
        onText={setText}
        textareaRef={textareaRef}
        placeholder={placeholder}
        attachments={uploads}
        onAttach={attach}
        onRemoveAttachment={removeUpload}
        streaming={chat.streaming}
        onSend={send}
        onStop={() => session.stop()}
        assistants={assistants}
        assistantId={assistantId}
        onPickAssistant={onPickAssistant}
        voice={voice}
        disclaimer={disclaimer}
      />
      {historyOpen && (
        <ChatHistory
          threads={chat.threads}
          loading={chat.historyLoading}
          currentId={chat.threadId}
          onOpen={(thread) => {
            onCloseHistory();
            void session.openThread(thread.id, thread.title);
          }}
          onRename={(threadId, title) => session.renameThread(threadId, title)}
          onDelete={(threadId) => session.deleteThread(threadId)}
          onClose={onCloseHistory}
        />
      )}
    </div>
  );
});
