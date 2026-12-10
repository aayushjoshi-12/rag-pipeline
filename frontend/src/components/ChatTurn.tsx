import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { queryTerms, termRegExp } from '../citations'
import type { ChatState } from '../store'
import { useCan } from '../store/auth'
import { AnswerText } from './AnswerText'
import { Icon } from './Icon'
import { SourceList } from './SourceList'
import { Alert } from './ui'

/** One question and its answer. `idPrefix` keeps source-row ids unique across the thread. */
export function ChatTurn({ chat, idPrefix }: { chat: ChatState; idPrefix: string }) {
  const canOpenDocs = useCan('documents:read')
  const [flash, setFlash] = useState<number | null>(null)
  const flashTimer = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(flashTimer.current), [])
  const re = useMemo(() => termRegExp(queryTerms(chat.question)), [chat.question])
  /** Scroll to the source row, move focus there and flash it. */
  const jump = useCallback(
    (n: number) => {
      const el = document.getElementById(`${idPrefix}src-${n}`)
      if (!el) return
      const calm = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
      el.scrollIntoView?.({ behavior: calm ? 'auto' : 'smooth', block: 'center' })
      el.focus({ preventScroll: true })
      setFlash(n)
      window.clearTimeout(flashTimer.current)
      flashTimer.current = window.setTimeout(() => setFlash(null), 2200)
    },
    [idPrefix],
  )

  return (
    <>
      <div className="msg msg-user">
        <div className="bubble">{chat.question}</div>
      </div>
      {chat.pending && !chat.response && (
        <div className="msg msg-bot" aria-busy="true">
          <div className="card bot-card">
            <p className="thinking">
              <span className="typing" aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              Searching documents and writing an answer…
            </p>
          </div>
        </div>
      )}
      {chat.stopped && !chat.response && (
        <div className="msg msg-bot">
          <p className="muted small" role="status">
            Stopped.
          </p>
        </div>
      )}
      {chat.response && (
        <div className="msg msg-bot">
          <section
            aria-label="answer"
            className="card bot-card"
            aria-busy={chat.streaming ? 'true' : undefined}
          >
            <div className="bot-label">
              <span className="brand-mark brand-mark-sm">
                <Icon name="logo" size={12} />
              </span>
              Answer
            </div>
            <div className={chat.streaming ? 'answer is-streaming' : 'answer'}>
              <AnswerText
                text={chat.response.answer}
                sources={chat.response.sources}
                re={re}
                onCite={jump}
                streaming={chat.streaming}
              />
              {chat.streaming && chat.response.answer === '' && (
                <span className="typing" aria-label="Writing the answer">
                  <i />
                  <i />
                  <i />
                </span>
              )}
            </div>
            {chat.stopped && (
              <p className="muted small" role="status">
                Stopped. {chat.response.answer ? 'The answer above is partial.' : ''}
              </p>
            )}
            {chat.done?.cache === 'hit' && (
              <p className="muted small">Served from the answer cache.</p>
            )}
            {(chat.done?.saved === false || chat.response.saved === false) && (
              <p className="muted small" role="status">
                This answer could not be saved to the conversation.
              </p>
            )}
            {chat.response.sources.length === 0 ? (
              <p className="notice">
                <Icon name="alert" size={16} />
                No relevant documents were found for this question, so there are no sources.
              </p>
            ) : (
              <>
                <h2 className="sources-title">
                  Sources <span className="muted num">{chat.response.sources.length}</span>
                </h2>
                <SourceList
                  sources={chat.response.sources}
                  re={re}
                  flash={flash}
                  canOpen={canOpenDocs}
                  onJump={jump}
                  idPrefix={idPrefix}
                />
              </>
            )}
          </section>
        </div>
      )}
      {chat.error && (
        <div className="msg msg-bot">
          <Alert>{chat.error}</Alert>
        </div>
      )}
    </>
  )
}
