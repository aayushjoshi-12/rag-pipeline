import '@testing-library/jest-dom/vitest'
import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api/client'
import { useStore } from '../store'
import { useAuth } from '../store/auth'
import { renderAt, resetStore } from '../test/helpers'
import type { Conversation } from '../types'

vi.mock('../config', () => ({ POLL_MS: 10 }))
vi.mock('../api/client', () => ({
  api: {
    health: vi.fn(),
    listDocuments: vi.fn(),
    chat: vi.fn(),
    chatStream: vi.fn(),
    listConversations: vi.fn(),
    createConversation: vi.fn(),
    getConversation: vi.fn(),
    renameConversation: vi.fn(),
    deleteConversation: vi.fn(),
  },
  ApiError: class ApiError extends Error {},
}))
const m = vi.mocked(api)

const conv = (id: string, title: string): Conversation => ({
  id,
  title,
  created_at: '2026-12-01T10:00:00',
  updated_at: '2026-12-01T10:00:00',
})
const source = {
  text: 'The late fee is 5%.',
  document_id: 'd1000000-0000-0000-0000-000000000001',
  chunk_index: 0,
  filename: 'fees.md',
  score: 0.1,
}
const stored = (role: 'user' | 'assistant', content: string) => ({
  role,
  content,
  sources: role === 'assistant' ? [source] : [],
  trace_id: null,
  created_at: '2026-12-01T10:00:00',
})

beforeEach(() => {
  vi.clearAllMocks()
  window.localStorage.clear()
  resetStore()
  m.listDocuments.mockResolvedValue([])
  m.health.mockResolvedValue({ status: 'ok', checks: {} })
  m.listConversations.mockResolvedValue([conv('c1', 'Late fees')])
  m.getConversation.mockResolvedValue({
    ...conv('c1', 'Late fees'),
    messages: [
      stored('user', 'What is the late fee?'),
      stored('assistant', 'It is 5% [1].'),
      stored('user', 'And the grace period?'),
      stored('assistant', '15 days [1].'),
    ],
  })
  m.createConversation.mockResolvedValue(conv('c2', 'New question'))
  m.renameConversation.mockResolvedValue(conv('c1', 'Fees'))
  m.deleteConversation.mockResolvedValue(undefined)
  m.chatStream.mockImplementation(async (_req, onEvent) => {
    onEvent({ event: 'sources', data: { sources: [source], cache: 'miss' } })
    onEvent({
      event: 'done',
      data: {
        answer: 'Answer [1].',
        usage: { prompt_tokens: 1, completion_tokens: 1 },
        cost_usd: 0,
        cache: 'miss',
        trace_id: null,
        saved: true,
      },
    })
  })
})

const ask = async (q: string) => {
  await userEvent.type(screen.getByLabelText('Question'), q)
  await userEvent.click(screen.getByRole('button', { name: 'Ask' }))
}
const open = async () => {
  await userEvent.click(await screen.findByRole('button', { name: 'Late fees' }))
  await screen.findByText('And the grace period?')
}
const sent = () => m.chatStream.mock.calls.map(([req]) => req)

describe('conversations', () => {
  it('reopens a saved chat with every turn and unique source rows', async () => {
    renderAt('/chat')
    await open()
    expect(screen.getByText('What is the late fee?')).toBeInTheDocument()
    expect(screen.getAllByLabelText('answer')).toHaveLength(2)
    const ids = [...document.querySelectorAll('.src-row')].map((e) => e.id)
    expect(new Set(ids).size).toBe(ids.length)
  })

  it('continues the open chat, and New chat starts an empty one', async () => {
    renderAt('/chat')
    await open()
    await ask('Any exceptions?')
    expect(sent()[0]).toMatchObject({ conversation_id: 'c1' })
    expect(m.createConversation).not.toHaveBeenCalled()
    expect(screen.getAllByLabelText('answer')).toHaveLength(3)

    await userEvent.click(screen.getByRole('button', { name: 'New chat' }))
    expect(screen.queryByLabelText('answer')).not.toBeInTheDocument()
    expect(screen.getByText('Ask your documents anything')).toBeInTheDocument()

    await ask('New question')
    await ask('Follow up')
    expect(m.createConversation).toHaveBeenCalledExactlyOnceWith('New question')
    expect(sent().slice(1)).toEqual([
      { question: 'New question', conversation_id: 'c2' },
      { question: 'Follow up', conversation_id: 'c2' },
    ])
    expect(screen.getAllByLabelText('answer')).toHaveLength(2)
  })

  it('shows an error when the chat cannot be created', async () => {
    m.createConversation.mockRejectedValue(new Error('database is down'))
    renderAt('/chat')
    await ask('Hello?')
    expect(await screen.findByRole('alert')).toHaveTextContent('database is down')
    expect(m.chatStream).not.toHaveBeenCalled()
  })

  it('renames a chat', async () => {
    renderAt('/chat')
    await userEvent.click(await screen.findByRole('button', { name: 'Rename Late fees' }))
    const input = screen.getByLabelText('Chat title')
    await userEvent.clear(input)
    await userEvent.type(input, 'Fees{Enter}')
    expect(m.renameConversation).toHaveBeenCalledWith('c1', 'Fees')
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })

  it('deletes the open chat after confirmation', async () => {
    renderAt('/chat')
    await open()
    m.listConversations.mockResolvedValue([])
    await userEvent.click(screen.getByRole('button', { name: 'Delete Late fees' }))
    expect(m.deleteConversation).not.toHaveBeenCalled()
    await userEvent.click(
      within(screen.getByRole('dialog')).getByRole('button', { name: 'Delete' }),
    )
    expect(m.deleteConversation).toHaveBeenCalledWith('c1')
    expect(await screen.findByText('No saved chats yet.')).toBeInTheDocument()
    expect(screen.queryByLabelText('answer')).not.toBeInTheDocument()
  })

  it('forgets the threads when another user signs in', async () => {
    renderAt('/chat')
    await open()
    m.listConversations.mockResolvedValue([])
    act(() => useAuth.setState((s) => ({ me: { ...s.me!, id: 'u2' } })))
    await waitFor(() => expect(screen.queryByLabelText('answer')).not.toBeInTheDocument())
    expect(useStore.getState().conversationId).toBeNull()
  })
})
