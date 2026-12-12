import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { resolve } from 'path';

function planningEntry() {
  return {
    name: 'planning-entry',
    generateBundle(_options, bundle) {
      const entry = 'app-entry.js';
      const pending = new Set([entry]);
      for (const filename of pending) {
        const chunk = bundle[filename];
        if (chunk?.type !== 'chunk') { continue; }
        for (const id of chunk.moduleIds) {
          if (id.includes('/node_modules/monaco-editor/') || id.endsWith('/utils/monacoSetup.js')) {
            this.error(`The initial page payload imports the code editor through ${filename}`);
          }
        }
        for (const dependency of chunk.imports) { pending.add(dependency); }
      }
      // Running Flask processes can still have the classic script tag cached.
      this.emitFile({ type: 'asset', fileName: 'app.js', source: `import('./${entry}');\n` });
    },
  };
}

// Flask serves the entry and its local chunks from the same static directory.
export default defineConfig({
  plugins: [react(), planningEntry()],
  base: './',
  define: {
    'process.env.NODE_ENV': JSON.stringify('production'),
    'process.env': '{}',
  },
  build: {
    outDir: resolve(__dirname, '../static/build'),
    emptyOutDir: true,
    sourcemap: true,
    rollupOptions: {
      input: { app: resolve(__dirname, 'src/main.jsx') },
      output: {
        entryFileNames: 'app-entry.js',
        assetFileNames: ({ name }) => {
          return name === 'app.css' ? 'app.css' : 'assets/[name]-[hash][extname]';
        },
        onlyExplicitManualChunks: true,
        manualChunks(id) {
          if (id.includes('/node_modules/monaco-editor/')) { return 'monaco'; }
        },
      },
    },
  },
});
