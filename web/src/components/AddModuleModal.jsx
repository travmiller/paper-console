import React, { useEffect, useRef, useState } from 'react';
import { useModuleTypes } from '../hooks/useModuleTypes';
import { groupModuleTypes, MODULE_TAGLINES } from '../lib/moduleCatalog';
import Icon from './editor/icons';
import './editor/editor.css';

/** Create a module: grouped rows with the receipt's icon, its name and what it prints. */
const AddModuleModal = ({ channelPosition, onClose, onCreateModule, onAssignModule, onOpenEdit, isUnassigned = false }) => {
  const backdropDown = useRef(false);
  const { moduleTypes } = useModuleTypes();
  const [creating, setCreating] = useState(null);
  const open = channelPosition !== null || isUnassigned;

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event) => event.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      window.removeEventListener('keydown', onKey);
      document.body.style.overflow = previous;
    };
  }, [open, onClose]);

  if (!open) return null;

  const create = async (type) => {
    if (creating) return;
    setCreating(type.id);
    try {
      const newModule = await onCreateModule(type.id);
      if (newModule) {
        if (channelPosition) await onAssignModule(channelPosition, newModule.id);
        onClose();
        onOpenEdit(newModule.id, newModule);
      }
    } finally {
      setCreating(null);
    }
  };

  return (
    <div
      className='ed ed-backdrop'
      onMouseDown={(event) => {
        backdropDown.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget && backdropDown.current) onClose();
        backdropDown.current = false;
      }}
    >
      <div className='ed-panel' role='dialog' aria-modal='true' aria-labelledby='add-module-title'>
        <header className='ed-head' style={{ alignItems: 'center' }}>
          <h3 id='add-module-title' className='ed-title'>
            {channelPosition ? `Add a module to channel ${channelPosition}` : 'Create a module'}
          </h3>
          <button type='button' className='ed-x' onClick={onClose} aria-label='Close'>
            <Icon name='x' />
          </button>
        </header>
        <div className='ed-scroll'>
          <div className='ed-body'>
            {groupModuleTypes(moduleTypes).map((group) => (
              <section key={group.title} className='cgrp'>
                <h4 className='sec'>{group.title}</h4>
                <div className='cgrid'>
                  {group.types.map((type) => (
                    <button key={type.id} type='button' className='crow' disabled={Boolean(creating)} onClick={() => create(type)}>
                      <span className='ci'>
                        <Icon name={type.icon} />
                      </span>
                      <span className='t'>
                        <b>{type.label}</b>
                        <small>{creating === type.id ? 'Adding…' : MODULE_TAGLINES[type.id] || type.description}</small>
                      </span>
                      {!type.offline ? <span className='net'>Needs internet</span> : null}
                    </button>
                  ))}
                </div>
              </section>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
};

export default AddModuleModal;
