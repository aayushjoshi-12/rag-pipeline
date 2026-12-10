import { create } from 'zustand'
import { api } from '../api/client'
import { StreamUnavailableError } from '../api/stream'
import { useAuth } from './auth'
import type {
  ChatDone,
  ChatRequest,
  ChatResponse,
  Conversation,
  ConversationMessage,
  Document,
  Job,
} from '../types'

export interface ChatState {
  question: string
  /** Assembled incrementally while streaming: sources arrive first, `answer` grows token by token. */
  response: ChatResponse | null
  /** A request is in flight (stream open or waiting for sources). */
  pending: boolean
  error: string | null
  /** Tokens may still arrive (the stream is open and `response` exists). */
  streaming?: boolean
  /** The user pressed Stop; `response` holds the partial answer, if any. */
  stopped?: boolean
  /** From the final `done` event. */
  done?: ChatDone
}

interface AppState {
  documents: Document[]
  jobs: Record<string, Job>
  loading: boolean
  error: string | null
  /** The newest turn of the open thread (blank on a new chat). */
  chat: ChatState
  /** The turns before `chat`, oldest first. */
  history: ChatState[]
  /** The open saved conversation; null on a new chat that has not been sent yet. */
  conversationId: string | null
  conversations: Conversation[]
  /** Listing, opening, renaming or deleting a conversation failed. */
  conversationError: string | null
  refreshConversations: () => Promise<void>
  newChat: () => void
  openConversation: (id: string) => Promise<void>
  renameConversation: (id: string, title: string) => Promise<void>
  deleteConversation: (id: string) => Promise<void>
  refreshDocuments: () => Promise<void>
  trackJob: (job: Job) => void
  pollJob: (jobId: string) => Promise<Job>
  removeDocument: (id: string) => Promise<void>
  ask: (
    question: string,
    documentIds?: string[],
    retrieval?: Pick<ChatRequest, 'mode' | 'fusion' | 'top_k' | 'neighbors'>,
  ) => Promise<void>
  /** Abort the running chat request (the server then cancels the upstream LLM call). */
  stopChat: () => void
}

let chatAbort: AbortController | null = null
/** Bumped whenever the open thread changes, so a slow load cannot overwrite a newer choice. */
let threadSeq = 0

const blankTurn = (): ChatState => ({ question: '', response: null, pending: false, error: null })

/** Stop any running answer and forget it: its later events no longer match `chatAbort`. */
function leaveThread(): number {
  chatAbort?.abort()
  chatAbort = null
  return ++threadSeq
}

/** Stored messages (question, answer, question, ...) as finished turns. */
function turnsOf(messages: ConversationMessage[]): ChatState[] {
  const turns: ChatState[] = []
  for (const m of messages) {
    const last = turns[turns.length - 1]
    if (m.role === 'user') turns.push({ ...blankTurn(), question: m.content })
    else if (last) last.response = { answer: m.content, sources: m.sources }
  }
  return turns
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

export const useStore = create<AppState>((set, get) => ({
  documents: [],
  jobs: {},
  loading: false,
  error: null,
  chat: blankTurn(),
  history: [],
  conversationId: null,
  conversations: [],
  conversationError: null,

  refreshConversations: async () => {
    try {
      set({ conversations: await api.listConversations(), conversationError: null })
    } catch (e) {
      set({ conversationError: message(e) })
    }
  },

  newChat: () => {
    leaveThread()
    set({ chat: blankTurn(), history: [], conversationId: null, conversationError: null })
  },

  openConversation: async (id) => {
    const seq = leaveThread()
    set({ chat: blankTurn(), history: [], conversationId: id, conversationError: null })
    try {
      const turns = turnsOf((await api.getConversation(id)).messages)
      if (seq !== threadSeq) return
      set({ history: turns.slice(0, -1), chat: turns[turns.length - 1] ?? blankTurn() })
    } catch (e) {
      if (seq === threadSeq) set({ conversationId: null, conversationError: message(e) })
    }
  },

  renameConversation: async (id, title) => {
    try {
      await api.renameConversation(id, title)
      await get().refreshConversations()
    } catch (e) {
      set({ conversationError: message(e) })
    }
  },

  deleteConversation: async (id) => {
    try {
      await api.deleteConversation(id)
      if (get().conversationId === id) get().newChat()
      await get().refreshConversations()
    } catch (e) {
      set({ conversationError: message(e) })
    }
  },

  refreshDocuments: async () => {
    set({ loading: true, error: null })
    try {
      set({ documents: await api.listDocuments(), loading: false })
    } catch (e) {
      set({ loading: false, error: message(e) })
    }
  },

  trackJob: (job) => set((s) => ({ jobs: { ...s.jobs, [job.id]: job } })),

  pollJob: async (jobId) => {
    const job = await api.getJob(jobId)
    get().trackJob(job)
    return job
  },

  removeDocument: async (id) => {
    await api.deleteDocument(id)
    set((s) => ({ documents: s.documents.filter((d) => d.id !== id) }))
  },

  stopChat: () => chatAbort?.abort(),

  ask: async (question, documentIds, retrieval) => {
    chatAbort?.abort()
    const controller = new AbortController()
    chatAbort = controller
    threadSeq++
    const req: ChatRequest = {
      question,
      ...(documentIds && documentIds.length > 0 ? { document_ids: documentIds } : {}),
      ...retrieval,
    }
    // This request's state only; a newer request replaces `chat` entirely, so stale events are dropped.
    const update = (patch: Partial<ChatState>) => {
      if (chatAbort === controller) set((s) => ({ chat: { ...s.chat, ...patch } }))
    }
    set((s) => ({
      history: s.chat.question ? [...s.history, s.chat] : s.history,
      chat: { question, response: null, pending: true, error: null },
    }))

    let terminal = false
    let tokens = 0
    try {
      let conversationId = get().conversationId
      if (!conversationId) {
        const created = await api.createConversation(question)
        if (chatAbort !== controller) return // the user moved to another thread meanwhile
        conversationId = created.id
        set((s) => ({ conversationId, conversations: [created, ...s.conversations] }))
        if (controller.signal.aborted) throw new DOMException('aborted', 'AbortError')
      }
      req.conversation_id = conversationId
      await api.chatStream(
        req,
        (e) => {
          if (e.event === 'sources') {
            update({ response: { answer: '', sources: e.data.sources }, streaming: true })
          } else if (e.event === 'token') {
            tokens++
            set((s) =>
              chatAbort === controller && s.chat.response
                ? {
                    chat: {
                      ...s.chat,
                      response: {
                        ...s.chat.response,
                        answer: s.chat.response.answer + e.data.text,
                      },
                    },
                  }
                : s,
            )
          } else if (e.event === 'done') {
            terminal = true
            set((s) =>
              chatAbort === controller && s.chat.response
                ? {
                    chat: {
                      ...s.chat,
                      response: { ...s.chat.response, answer: e.data.answer },
                      pending: false,
                      streaming: false,
                      done: e.data,
                    },
                  }
                : s,
            )
          } else {
            terminal = true
            update({ pending: false, streaming: false, error: e.data.detail })
          }
        },
        controller.signal,
      )
      if (!terminal) {
        if (tokens === 0) throw new StreamUnavailableError('the stream ended without an answer')
        update({ pending: false, streaming: false, error: 'The answer stream ended unexpectedly.' })
      }
    } catch (e) {
      if (controller.signal.aborted) {
        update({ pending: false, streaming: false, stopped: true })
      } else if (e instanceof StreamUnavailableError) {
        // could not open the stream (old backend, proxy that breaks SSE): the plain endpoint still works
        try {
          const response = await api.chat(req)
          update({ response, pending: false, streaming: false, error: null })
        } catch (e2) {
          if (controller.signal.aborted) update({ pending: false, stopped: true })
          else update({ response: null, pending: false, streaming: false, error: message(e2) })
        }
      } else {
        update({ pending: false, streaming: false, error: message(e) })
      }
    } finally {
      if (chatAbort === controller) {
        chatAbort = null
        // the answered thread moves to the top of the list
        if (get().conversationId) void get().refreshConversations()
      }
    }
  },
}))

// Threads are private: drop them as soon as the signed-in user changes or leaves.
useAuth.subscribe((now, before) => {
  if (now.me?.id === before.me?.id) return
  leaveThread()
  useStore.setState({
    chat: blankTurn(),
    history: [],
    conversationId: null,
    conversations: [],
    conversationError: null,
  })
})
