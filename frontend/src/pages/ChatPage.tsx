import { useEffect, useRef, useState } from 'react'
import { ChatTurn } from '../components/ChatTurn'
import { ConversationList } from '../components/ConversationList'
import { DocumentPicker } from '../components/DocumentPicker'
import { Icon } from '../components/Icon'
import { RetrievalOptions } from '../components/RetrievalOptions'
import { EmptyState, PageHeader } from '../components/ui'
import { loadPrefs, requestOverrides, savePrefs, type RetrievalPrefs } from '../retrieval'
import { useStore } from '../store'

export default function ChatPage() {
  const { documents, refreshDocuments, chat, history, conversationId, ask, stopChat } = useStore()
  const [question, setQuestion] = useState('')
  const [selected, setSelected] = useState<string[]>([])
  const [prefs, setPrefs] = useState<RetrievalPrefs>(loadPrefs)
  const changePrefs = (next: RetrievalPrefs) => {
    setPrefs(next)
    savePrefs(next)
  }

  useEffect(() => {
    void refreshDocuments()
  }, [refreshDocuments])

  const submit = () => {
    if (question.trim() && !chat.pending) {
      const ids = new Set(documents.filter((d) => d.status === 'ready').map((d) => d.id))
      void ask(
        question.trim(),
        selected.filter((id) => ids.has(id)),
        requestOverrides(prefs),
      )
      setQuestion('')
    }
  }
  const turns = chat.question ? [...history, chat] : history
  // bring the newest question into view when one is asked or a thread is opened
  const newest = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (turns.length > 1) newest.current?.scrollIntoView?.({ block: 'start' })
  }, [turns.length, conversationId])

  return (
    <div className="chat">
      <PageHeader
        title="Chat"
        description="Ask questions in plain language; answers cite the passages they came from."
      />

      <div className="chat-layout">
        <ConversationList />
        <div className="chat-main">
          <div className="conversation" aria-live="polite">
            {turns.length === 0 && !conversationId && (
              <EmptyState icon="sparkles" title="Ask your documents anything">
                Pick documents below to narrow the search, or leave &ldquo;All documents&rdquo; to
                search the whole library.
              </EmptyState>
            )}
            {turns.map((turn, i) => (
              <div key={i} ref={i === turns.length - 1 ? newest : undefined} className="turn">
                <ChatTurn chat={turn} idPrefix={i === turns.length - 1 ? '' : `t${i}-`} />
              </div>
            ))}
          </div>

          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <div className="composer-tools">
              <DocumentPicker documents={documents} selected={selected} onChange={setSelected} />
              <RetrievalOptions value={prefs} onChange={changePrefs} />
            </div>
            <div className="composer-row">
              <label className="sr-only" htmlFor="chat-question">
                Question
              </label>
              <textarea
                id="chat-question"
                autoComplete="off"
                className="input composer-input"
                rows={1}
                placeholder="Ask a question about your documents…"
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !e.shiftKey) {
                    e.preventDefault()
                    submit()
                  }
                }}
              />
              {chat.pending ? (
                <button type="button" className="btn" onClick={stopChat}>
                  Stop
                </button>
              ) : (
                <button type="submit" className="btn btn-primary" disabled={!question.trim()}>
                  <Icon name="send" size={15} />
                  Ask
                </button>
              )}
            </div>
          </form>
        </div>
      </div>
    </div>
  )
}
