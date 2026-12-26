import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { expect, test, vi } from 'vitest';
import BrowserPane from './BrowserPane.jsx';
import { addChatTab, closeBrowserTab, EMPTY_BROWSER } from './browserTabs.js';
import { chatName, owningTask, sideChatId } from '../utils/sideChat.js';

vi.mock('./SideChat.jsx', () => {
  return { default: ({ chatId }) => { return <div data-testid="side-chat">{chatId}</div>; } };
});

function open(...keys) {
  return keys.reduce((state, key) => { return addChatTab(state, key, 'A'); }, EMPTY_BROWSER);
}

test('each new chat takes the lowest number not open, so a closed one comes back', () => {
  let state = open(1, 2);
  expect(state.tabs.map((tab) => tab.chat)).toEqual([1, 2]);
  state = addChatTab(closeBrowserTab(state, 1), 3, 'A');
  expect(state.tabs.map((tab) => tab.chat)).toEqual([2, 1]);
});

test('a side chat belongs to its task and is named after it', () => {
  expect(owningTask(sideChatId('UNA-1', 2))).toBe('UNA-1');
  expect(owningTask('UNA-1')).toBe('UNA-1');
  expect(chatName(sideChatId('UNA-1', 1))).toBe('UNA-1 · Chat 2');
});

test('the pane offers a new chat tab and shows the chat that is on', async () => {
  const state = open(1);
  const addChat = vi.fn();
  const browser = {
    ...state, visible: true, tasks: new Map([['A', state]]), addChat,
    select: vi.fn(), close: vi.fn(), openFiles: vi.fn(),
  };
  render(<BrowserPane browser={browser} />);
  await waitFor(() => { expect(screen.getByTestId('side-chat')).toHaveTextContent('A~chat1'); });
  act(() => { fireEvent.click(screen.getByLabelText('New chat tab')); });
  expect(addChat).toHaveBeenCalled();
});
