import { useCallback, useEffect, useState } from 'react'
import { useStore } from '../store'
import { Icon } from './Icon'
import { Alert, Dialog } from './ui'
import type { Conversation } from '../types'

type Editing = { kind: 'rename' | 'delete'; conversation: Conversation }

const label = (c: Conversation) => c.title || 'Untitled chat'

/** New chat plus the signed-in user's saved chats, most recent first. Pinned while the thread scrolls;
 * on narrow screens the list is folded behind History. */
export function ConversationList() {
  const [listOpen, setListOpen] = useState(false)
  const {
    newChat,
    conversations,
    conversationId,
    conversationError,
    refreshConversations,
    openConversation,
    renameConversation,
    deleteConversation,
  } = useStore()
  const [editing, setEditing] = useState<Editing | null>(null)
  const [title, setTitle] = useState('')
  const close = useCallback(() => setEditing(null), [])

  useEffect(() => {
    void refreshConversations()
  }, [refreshConversations])

  const confirm = () => {
    if (!editing) return
    const { kind, conversation } = editing
    if (kind === 'delete') void deleteConversation(conversation.id)
    else if (title.trim()) void renameConversation(conversation.id, title.trim())
    else return
    close()
  }

  return (
    <nav className={listOpen ? 'threads is-open' : 'threads'} aria-label="Conversations">
      <div className="threads-bar">
        <button
          type="button"
          className="btn btn-primary"
          onClick={() => {
            newChat()
            setListOpen(false)
          }}
        >
          <Icon name="plus" size={15} />
          New chat
        </button>
        <button
          type="button"
          className="btn btn-secondary threads-toggle"
          aria-expanded={listOpen}
          onClick={() => setListOpen((v) => !v)}
        >
          <Icon name="clock" size={15} />
          History
        </button>
      </div>
      {conversationError && <Alert>{conversationError}</Alert>}
      {conversations.length === 0 && (
        <p className="muted small threads-list">No saved chats yet.</p>
      )}
      <ul className="threads-list">
        {conversations.map((c) => (
          <li key={c.id} className={c.id === conversationId ? 'thread is-open' : 'thread'}>
            <button
              type="button"
              className="thread-title truncate"
              title={label(c)}
              aria-current={c.id === conversationId ? 'true' : undefined}
              onClick={() => {
                void openConversation(c.id)
                setListOpen(false)
              }}
            >
              {label(c)}
            </button>
            <button
              type="button"
              className="thread-action"
              aria-label={`Rename ${label(c)}`}
              onClick={() => {
                setTitle(c.title)
                setEditing({ kind: 'rename', conversation: c })
              }}
            >
              <Icon name="edit" size={14} />
            </button>
            <button
              type="button"
              className="thread-action"
              aria-label={`Delete ${label(c)}`}
              onClick={() => setEditing({ kind: 'delete', conversation: c })}
            >
              <Icon name="trash" size={14} />
            </button>
          </li>
        ))}
      </ul>
      {editing && (
        <Dialog
          title={editing.kind === 'rename' ? 'Rename chat' : 'Delete chat'}
          onEscape={close}
          footer={
            <>
              <button type="button" className="btn btn-secondary" onClick={close}>
                Cancel
              </button>
              <button
                type="button"
                className={editing.kind === 'delete' ? 'btn btn-danger' : 'btn btn-primary'}
                onClick={confirm}
              >
                {editing.kind === 'delete' ? 'Delete' : 'Save'}
              </button>
            </>
          }
        >
          {editing.kind === 'delete' ? (
            <p>
              Delete “{label(editing.conversation)}” and all its messages? This cannot be undone.
            </p>
          ) : (
            <input
              className="input"
              aria-label="Chat title"
              maxLength={200}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onKeyDown={(e) => {
                if (e.key !== 'Enter') return
                e.preventDefault() // or the keypress re-clicks the button that regains focus
                confirm()
              }}
            />
          )}
        </Dialog>
      )}
    </nav>
  )
}
