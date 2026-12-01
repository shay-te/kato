import { describe, test, expect, afterEach } from 'vitest';
import { render, act, screen } from '@testing-library/react';
import { chatPermissionSlot, useChatPermissionSlot } from './chatPermissionSlotStore.js';
import ChatPermissionSlot from '../components/ChatPermissionSlot.jsx';

afterEach(() => {
  chatPermissionSlot.detach(chatPermissionSlot.current());
});

function SlotReader() {
  const node = useChatPermissionSlot();
  return <output data-testid="slot">{node ? node.id || 'node' : 'none'}</output>;
}

describe('chatPermissionSlot', () => {
  test('a slot unmounting after its replacement attached keeps the replacement', () => {
    const old = document.createElement('div');
    const replacement = document.createElement('div');
    chatPermissionSlot.attach(old);
    chatPermissionSlot.attach(replacement);
    chatPermissionSlot.detach(old);
    expect(chatPermissionSlot.current()).toBe(replacement);
    chatPermissionSlot.detach(replacement);
    expect(chatPermissionSlot.current()).toBeNull();
  });

  test('attaching nothing changes nothing', () => {
    const node = document.createElement('div');
    chatPermissionSlot.attach(node);
    chatPermissionSlot.attach(null);
    chatPermissionSlot.detach(null);
    expect(chatPermissionSlot.current()).toBe(node);
  });

  test('the component announces its node on mount and withdraws it on unmount', () => {
    render(<SlotReader />);
    expect(screen.getByTestId('slot')).toHaveTextContent('none');
    const view = render(<ChatPermissionSlot />);
    expect(screen.getByTestId('slot')).toHaveTextContent('chat-permission-slot');
    expect(chatPermissionSlot.current()).toBe(
      view.container.querySelector('#chat-permission-slot'),
    );
    act(() => { view.unmount(); });
    expect(screen.getByTestId('slot')).toHaveTextContent('none');
  });
});
