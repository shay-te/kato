import { afterEach, expect, test, vi } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import BrowserPane from './BrowserPane.jsx';
import EventLog from './EventLog.jsx';
import { readBrowserDocument } from './browserDocument.js';
import { useTaskBrowser } from '../hooks/useTaskBrowser.js';
import { MAXIMIZED_PANE, _resetMaximizedPanePref, readMaximizedPane, writeMaximizedPane } from '../utils/maximizedPanePref.js';

afterEach(() => {
  vi.unstubAllGlobals();
  _resetMaximizedPanePref();
  localStorage.clear();
});

function Task({ task = 'A', entries = [] }) {
  const browser = useTaskBrowser(task);
  const forget = () => { browser.forget([task]); };
  return (
    <>
      <button type="button" onClick={browser.toggle}>Toggle browser</button>
      <button type="button" onClick={forget}>Forget</button>
      <EventLog entries={entries} agentName="Claude" onOpenBrowserFiles={browser.openFiles} />
      <BrowserPane browser={browser} />
    </>
  );
}

function openBrowser() {
  const view = render(<Task />);
  fireEvent.click(screen.getByText('Toggle browser'));
  return view;
}

function choose(...files) {
  const picker = screen.getByLabelText('Choose local files');
  fireEvent.change(picker, { target: { files } });
  expect(picker.value).toBe('');
}

function button(name) {
  return screen.getByRole('button', { name });
}

function trackObjectUrls() {
  const urls = new Map();
  let next = 0;
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL(file) {
      const url = 'blob:local/' + ++next;
      urls.set(url, file);
      return url;
    }
    static revokeObjectURL(url) { urls.delete(url); }
  });
  return urls;
}

test('the picker opens a local README with source and a table, without loading remote images', async () => {
  openBrowser();
  const input = screen.getByLabelText('Choose local files');
  let opened = false;
  input.addEventListener('click', () => { opened = true; });
  fireEvent.click(button('Open local files'));
  expect(opened).toBe(true);
  choose();
  expect(screen.getByLabelText('Browser address')).toBeVisible();
  const markdown = '# Usage\n\n|Task|Status|\n|---|---|\n|Build|Ready|\n\n![private](https://example.org/track)';
  choose(new File([markdown], 'README', { type: 'application/octet-stream' }));
  expect(await screen.findByRole('heading', { name: 'Usage' })).toBeVisible();
  expect(screen.getByRole('table')).toHaveTextContent('Ready');
  expect(screen.queryByRole('img')).toBeNull();
  expect(screen.queryByLabelText('Browser address')).toBeNull();
  fireEvent.click(button('Source'));
  expect(screen.getByText(/# Usage/).textContent).toEqual(markdown);
  fireEvent.click(button('Preview'));
  expect(screen.getByRole('heading')).toHaveTextContent('Usage');
  fireEvent.click(button('Maximize browser'));
  expect(readMaximizedPane()).toBe(MAXIMIZED_PANE.BROWSER);
});

test('dropping local files opens separate tabs and leaves the live browser in place', async () => {
  const view = openBrowser();
  const input = screen.getByLabelText('Browser address');
  fireEvent.change(input, { target: { value: 'localhost:5173' } });
  fireEvent.click(button('Go'));
  const web = screen.getByTitle('Browser preview of localhost:5173');
  const pane = view.container.querySelector('.browser-workspace');
  const dataTransfer = { types: ['Files'], files: [
    new File(['# Preview'], 'README.md'), new File(['<strong>safe</strong>'], 'output.log'),
  ] };
  fireEvent.dragOver(pane, { dataTransfer });
  expect(screen.getByText(/Drop files to preview/)).toBeVisible();
  fireEvent.dragLeave(pane);
  expect(screen.queryByText(/Drop files to preview/)).toBeNull();
  fireEvent.dragEnter(pane, { dataTransfer });
  fireEvent.drop(pane, { dataTransfer });
  expect(await screen.findByRole('heading', { name: 'Preview' })).toBeVisible();
  expect(web).not.toBeVisible();
  expect(screen.queryByText(/Drop files to preview/)).toBeNull();
  fireEvent.click(button('output.log'));
  expect(await screen.findByText('<strong>safe</strong>')).toBeVisible();
  view.rerender(<Task task="B" />);
  expect(screen.queryByRole('button', { name: 'output.log' })).toBeNull();
  expect(screen.getByText('<strong>safe</strong>')).not.toBeVisible();
  view.rerender(<Task />);
  expect(screen.getByText('<strong>safe</strong>')).toBeVisible();
  fireEvent.click(button('localhost:5173'));
  expect(web).toBeVisible();
});

test('PDF and image URLs live for their own tab and are released on close and forget', async () => {
  const urls = trackObjectUrls();
  const view = openBrowser();
  choose(new File(['%PDF-1.7\n'], 'brief.PDF', { type: 'application/octet-stream' }),
    new File(['image data'], 'chart.png', { type: 'image/png' }));
  const pdf = await screen.findByLabelText('brief.PDF', { selector: 'object' });
  const image = await screen.findByAltText('chart.png');
  expect(urls.get(pdf.data).type).toBe('application/pdf');
  expect(pdf).toHaveAttribute('type', 'application/pdf');
  expect(urls.size).toBe(2);
  fireEvent.click(button('Toggle browser'));
  fireEvent.click(button('Toggle browser'));
  expect(urls.has(pdf.data)).toBe(true);
  fireEvent.click(button('Close brief.PDF tab'));
  expect(urls.has(pdf.data)).toBe(false);
  expect(image).toBeVisible();
  expect(urls.size).toBe(1);
  fireEvent.error(image);
  expect(screen.getByRole('alert')).toHaveTextContent('image could not be displayed');
  fireEvent.click(button('Forget'));
  expect(urls.size).toBe(0);
  expect(view.container.querySelector('.browser-pane')).toBeNull();
});

test('an HTML report uses the same isolated, opt-in script preview as chat', async () => {
  openBrowser();
  const html = '<h1>Summary</h1><script>document.body.append(1)</script>';
  choose(new File([html], 'results.html'));
  const frame = await screen.findByTitle('HTML preview');
  expect(frame.getAttribute('srcdoc')).toContain(html);
  expect(frame).toHaveAttribute('sandbox', '');
  fireEvent.click(button('Run JavaScript'));
  expect(screen.getByTitle('HTML preview')).toHaveAttribute('sandbox', 'allow-scripts');
  fireEvent.click(button('Source'));
  expect(screen.getByText(html)).toBeVisible();
  fireEvent.click(button('Preview'));
  expect(screen.getByTitle('HTML preview')).toHaveAttribute('sandbox', '');
});

test('empty, binary, malformed and unsupported files show errors and cannot run as HTML', async () => {
  openBrowser();
  choose(new File(['<script>bad()</script>'], 'fake.pdf'));
  expect(await screen.findByRole('alert')).toHaveTextContent('PDF');
  expect(document.querySelector('object, iframe')).toBeNull();
  expect(await readBrowserDocument(new File([], 'empty.txt'))).toMatchObject({ error: 'This file is empty.' });
  expect((await readBrowserDocument(new File(['\0\0\0'], 'bad.json'))).error).toMatch(/binary/);
  expect((await readBrowserDocument(new File(['zip'], 'file.zip'))).error).toMatch(/No preview/);
  const huge = await readBrowserDocument(new File(['x'.repeat(3 * 1024 * 1024)], 'large.html'));
  expect(huge.notice).toMatch(/plain text/);
  expect(huge.html).toBeUndefined();
  expect(huge.text).toHaveLength(2 * 1024 * 1024);
  vi.stubGlobal('FileReader', undefined);
  expect((await readBrowserDocument(new File(['content'], 'notes.txt'))).error).toMatch(/could not be read/);
});

test('a reply without a task keeps the pane action visible and explains why it is disabled', () => {
  const entries = [{ source: 'local', kind: 'user', text: 'Question' },
    { source: 'server', raw: { type: 'assistant', message: { content: [{ type: 'text', text: 'Answer' }] } } }];
  render(<EventLog entries={entries} agentName="Claude" />);
  const action = button('Open response in pane');
  expect(action).toBeDisabled();
  expect(action.getAttribute('data-tooltip')).toMatch(/Select a task/);
});

test('an assistant reply opens from maximized chat as a local Markdown snapshot without tool or prompt text', async () => {
  writeMaximizedPane(MAXIMIZED_PANE.CHAT);
  const reply = (text) => {
    return { source: 'server', raw: { type: 'assistant', message: { id: text, content: [{ type: 'text', text }] } } };
  };
  const entries = [{ source: 'local', kind: 'user', text: 'My prompt' },
    reply('# Build summary'), { source: 'local', kind: 'tool', text: 'internal command' },
    reply('**Success**\n\n```html\n<h1>Report</h1>\n```')];
  render(<Task entries={entries} />);
  fireEvent.click(button('Open response in pane'));
  expect(readMaximizedPane()).toBe(MAXIMIZED_PANE.NONE);
  const preview = within(screen.getByRole('region', { name: 'Claude response.md' }));
  expect(await preview.findByRole('heading')).toHaveTextContent('Build summary');
  expect(preview.getByText('Success').tagName).toBe('STRONG');
  expect(preview.getByTitle('HTML preview')).toHaveAttribute('sandbox', '');
  expect(preview.queryByText(/My prompt|internal command/)).toBeNull();
  fireEvent.click(preview.getAllByRole('button', { name: 'Source' })[0]);
  expect(preview.getByText(/# Build summary/)).toHaveTextContent('**Success**');
});
