import React, { useState } from 'react';
import Icon from '../editor/icons';
import { useEditor, EditorContent } from '@tiptap/react';
import StarterKit from '@tiptap/starter-kit';
import TaskList from '@tiptap/extension-task-list';
import TaskItem from '@tiptap/extension-task-item';

// Toolbar button: an icon, pressed while its style is on.
const ToolbarButton = ({ onClick, active, title, icon }) => (
  <button
    type="button"
    onMouseDown={(event) => event.preventDefault()}
    onClick={onClick}
    title={title}
    aria-label={title}
    aria-pressed={active}
    className={active ? 'on' : ''}
  >
    <Icon name={icon} />
  </button>
);

const Toolbar = ({ editor, isFullscreen, onToggleFullscreen }) => {
  if (!editor) return null;
  return (
    <div className="tb" role="toolbar" aria-label="Formatting">
      <ToolbarButton
        icon="text-h-one"
        title="Heading (Ctrl+Alt+1)"
        active={editor.isActive('heading', { level: 1 })}
        onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}
      />
      <ToolbarButton
        icon="text-b"
        title="Bold (Ctrl+B)"
        active={editor.isActive('bold')}
        onClick={() => editor.chain().focus().toggleBold().run()}
      />
      <ToolbarButton
        icon="text-italic"
        title="Italic (Ctrl+I)"
        active={editor.isActive('italic')}
        onClick={() => editor.chain().focus().toggleItalic().run()}
      />
      <i />
      <ToolbarButton
        icon="list-bullets"
        title="Bulleted list"
        active={editor.isActive('bulletList')}
        onClick={() => editor.chain().focus().toggleBulletList().run()}
      />
      <ToolbarButton
        icon="list-numbers"
        title="Numbered list"
        active={editor.isActive('orderedList')}
        onClick={() => editor.chain().focus().toggleOrderedList().run()}
      />
      <ToolbarButton
        icon="list-checks"
        title="Checklist"
        active={editor.isActive('taskList')}
        onClick={() => editor.chain().focus().toggleTaskList().run()}
      />
      <i />
      <ToolbarButton
        icon="minus"
        title="Divider line"
        active={false}
        onClick={() => editor.chain().focus().setHorizontalRule().run()}
      />
      <span className="sp" />
      <ToolbarButton
        icon={isFullscreen ? 'arrows-in' : 'arrows-out'}
        title={isFullscreen ? 'Exit full screen (Esc)' : 'Full screen'}
        active={false}
        onClick={onToggleFullscreen}
      />
    </div>
  );
};

/**
 * RichTextEditor - WYSIWYG editor using TipTap
 * Outputs TipTap JSON document content for storage/printing
 */
const RichTextEditor = ({ value, onChange, placeholder = 'Write a note…' }) => {
  const [isFullscreen, setIsFullscreen] = useState(false);
  
  const editor = useEditor({
    extensions: [
      StarterKit.configure({
        // We only need specific features
        heading: { levels: [1] },
        codeBlock: false,
        code: false,
        blockquote: false,
        strike: false,
      }),
      TaskList,
      TaskItem.configure({
        nested: false,
      }),
    ],
    content: normalizeContentDoc(value),
    shouldRerenderOnTransaction: true,
    onUpdate: ({ editor }) => {
      onChange(editor.getJSON());
    },
    editorProps: {
      attributes: {
        class: 'ed-rte-text',
      },
    },
  });

  // Update editor when external value changes
  React.useEffect(() => {
    if (editor && value !== undefined) {
      const nextDoc = normalizeContentDoc(value);
      const currentDoc = normalizeContentDoc(editor.getJSON());
      if (!areDocsEqual(currentDoc, nextDoc)) {
        // Sync external updates without emitting another change event
        editor.commands.setContent(nextDoc, false);
      }
    }
  }, [value, editor]);
  
  // Handle Escape key to exit fullscreen
  React.useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape' && isFullscreen) {
        setIsFullscreen(false);
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [isFullscreen]);

  return (
    <div className={`rte${isFullscreen ? ' full' : ''}`} style={{ '--rte-placeholder': JSON.stringify(placeholder) }}>
      <Toolbar 
        editor={editor} 
        isFullscreen={isFullscreen} 
        onToggleFullscreen={() => setIsFullscreen(!isFullscreen)} 
      />
      <div className="ed-rte-area">
        <EditorContent editor={editor} />
      </div>
      <style>{`
        .ProseMirror {
          min-height: ${isFullscreen ? 'calc(100vh - 60px)' : '200px'};
          padding: 12px 16px;
          font-family: 'IBM Plex Mono', monospace;
          font-size: 15px;
          line-height: 1.5;
          color: var(--color-text-main);
        }
        .ProseMirror:focus {
          outline: none;
        }
        .ProseMirror p {
          margin: 0.5em 0;
        }
        .ProseMirror h1 {
          font-size: 1.25em;
          font-weight: 700;
          margin: 0.75em 0 0.5em;
        }
        .ProseMirror strong {
          font-weight: 700;
        }
        .ProseMirror em {
          font-style: italic;
        }
        .ProseMirror ul, .ProseMirror.prose ul {
          list-style-type: disc !important;
          list-style-position: outside !important;
          padding-left: 1.5em !important;
          margin: 0.5em 0 !important;
        }
        .ProseMirror ol, .ProseMirror.prose ol {
          list-style-type: decimal !important;
          list-style-position: outside !important;
          padding-left: 1.5em !important;
          margin: 0.5em 0 !important;
        }
        .ProseMirror li, .ProseMirror.prose li {
          margin: 0.25em 0 !important;
          display: list-item !important;
        }
        .ProseMirror hr {
          border: none;
          border-top: 2px dashed var(--color-border-gray-400);
          margin: 1em 0;
        }
        /* Task List Styles */
        .ProseMirror ul[data-type="taskList"] {
          list-style: none !important;
          padding-left: 0 !important;
        }
        .ProseMirror ul[data-type="taskList"] li {
          display: flex !important;
          align-items: center;
          gap: 0.5em;
        }
        .ProseMirror ul[data-type="taskList"] li > label {
          flex-shrink: 0;
          margin-top: 0.15em;
        }
        .ProseMirror ul[data-type="taskList"] li > label input[type="checkbox"] {
          width: 1em;
          height: 1em;
          cursor: pointer;
        }
        .ProseMirror ul[data-type="taskList"] li > div {
          flex: 1;
        }
        /* Placeholder while the note is empty */
        .ProseMirror > p:only-child:has(> br.ProseMirror-trailingBreak:only-child)::before {
          content: var(--rte-placeholder);
          color: var(--color-text-gray-400);
          pointer-events: none;
          float: left;
          height: 0;
        }
      `}</style>
    </div>
  );
};

/**
 * Normalize stored note content into a valid TipTap doc.
 * Legacy string content is converted to plain paragraph nodes (no markdown parsing).
 */
function normalizeContentDoc(value) {
  if (value && typeof value === 'object' && value.type === 'doc' && Array.isArray(value.content)) {
    return value;
  }
  if (typeof value === 'string' && value.trim().length > 0) {
    return plainTextToDoc(value);
  }
  return createEmptyDoc();
}

function plainTextToDoc(text) {
  const lines = text.split('\n');
  const content = lines.map((line) => {
    if (!line.trim()) {
      return { type: 'paragraph' };
    }
    return {
      type: 'paragraph',
      content: [{ type: 'text', text: line }],
    };
  });
  return { type: 'doc', content: content.length > 0 ? content : [{ type: 'paragraph' }] };
}

function createEmptyDoc() {
  return {
    type: 'doc',
    content: [{ type: 'paragraph' }],
  };
}

function areDocsEqual(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

export default RichTextEditor;
