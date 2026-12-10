import React, { useEffect, useMemo, useRef, useState } from 'react';
import ModuleConfig from './ModuleConfig';
import { useModuleTypes } from '../hooks/useModuleTypes';
import { getModuleValidationErrors } from '../lib/moduleValidation';
import Icon from './editor/icons';
import { Field } from './editor/controls';
import ReceiptPreview from './editor/ReceiptPreview';
import './editor/editor.css';

const stableSort = (value) => {
  if (Array.isArray(value)) return value.map((item) => stableSort(item));
  if (value && typeof value === 'object') {
    return Object.keys(value)
      .sort()
      .reduce((acc, key) => {
        acc[key] = stableSort(value[key]);
        return acc;
      }, {});
  }
  return value;
};

const stableSerialize = (value) => JSON.stringify(stableSort(value));

const problemsText = (count) => `${count} ${count === 1 ? 'thing' : 'things'} to fix before this can print`;

/**
 * The module editor. A full-height sheet on phones, a centred panel on desktop.
 * × saves and closes (so do Escape and a click outside); Delete waits at the bottom of the form.
 */
const EditModuleModal = ({ moduleId, module, setModule, onClose, onSave, onDelete, isNew = false }) => {
  const backdropDown = useRef(false);
  const scrollRef = useRef(null);
  const initialSnapshotRef = useRef('');
  const trackedModuleIdRef = useRef(null);
  const { moduleTypes } = useModuleTypes();
  const [showValidation, setShowValidation] = useState(false);
  const [showBanner, setShowBanner] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [hasUserEdited, setHasUserEdited] = useState(false);
  const [saveError, setSaveError] = useState('');
  const [nameTouched, setNameTouched] = useState(false);

  useEffect(() => {
    if (!moduleId || !module) return;
    if (trackedModuleIdRef.current === moduleId) return;
    trackedModuleIdRef.current = moduleId;
    initialSnapshotRef.current = stableSerialize(module);
    setShowValidation(false);
    setShowBanner(false);
    setIsSaving(false);
    setHasUserEdited(false);
    setSaveError('');
    setNameTouched(false);
  }, [moduleId, module]);

  useEffect(() => {
    if (!module || hasUserEdited) return;
    // Some widgets normalise values on first render; treat that as the starting point.
    initialSnapshotRef.current = stableSerialize(module);
  }, [module, hasUserEdited]);

  const open = moduleId !== null && Boolean(module);

  // Keep the page behind still while the editor is open.
  useEffect(() => {
    if (!open) return undefined;
    const previous = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = previous;
    };
  }, [open]);

  const validationErrors = useMemo(() => getModuleValidationErrors(module), [module]);
  const issueCount = Object.keys(validationErrors).length;
  const typeDef = moduleTypes.find((t) => t.id === module?.type);
  const description = typeDef?.configSchema?.description || typeDef?.description || '';
  const isDirty = stableSerialize(module) !== initialSnapshotRef.current;

  useEffect(() => {
    if (issueCount === 0) setShowBanner(false);
  }, [issueCount]);

  const markEdited = () => {
    setHasUserEdited(true);
    setSaveError('');
  };

  const save = async () => {
    if (!hasUserEdited || !isDirty) return true;
    try {
      setIsSaving(true);
      setSaveError('');
      const savedModule = await Promise.resolve(onSave(moduleId, module));
      initialSnapshotRef.current = stableSerialize(savedModule || module);
      setHasUserEdited(false);
      return true;
    } catch (error) {
      setSaveError(error instanceof Error ? error.message : 'Couldn’t save. Try again.');
      return false;
    } finally {
      setIsSaving(false);
    }
  };

  const showProblems = () => {
    setShowValidation(true);
    setShowBanner(true);
    scrollRef.current?.scrollTo({ top: 0, behavior: 'smooth' });
  };

  const close = async ({ anyway = false } = {}) => {
    if (isSaving) return;
    const changed = hasUserEdited && isDirty;
    if (!anyway && !showBanner && issueCount > 0 && (changed || isNew)) {
      showProblems();
      return;
    }
    if (await save()) onClose();
  };

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      if (document.querySelector('.rte.full, .ed-full')) return;
      close();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  // A link to General settings (Astronomy's location): save, then get out of the way.
  useEffect(() => {
    if (!open) return undefined;
    const onOpenGeneral = () => close({ anyway: true });
    window.addEventListener('pc1:open-general-settings', onOpenGeneral);
    return () => window.removeEventListener('pc1:open-general-settings', onOpenGeneral);
  });

  if (!open) return null;

  const nameError = (showValidation || nameTouched) && validationErrors.name ? validationErrors.name : '';

  return (
    <div
      className='ed ed-backdrop'
      onMouseDown={(event) => {
        backdropDown.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget && backdropDown.current) close();
        backdropDown.current = false;
      }}
    >
      <div className='ed-panel' role='dialog' aria-modal='true' aria-labelledby='edit-module-title'>
        <header className='ed-head'>
          <span className='ed-icon'>
            <Icon name={typeDef?.icon} />
          </span>
          <div style={{ minWidth: 0 }}>
            <h3 id='edit-module-title' className='ed-title'>
              {typeDef?.label || 'Module'}
            </h3>
            {description ? <p className='ed-desc'>{description}</p> : null}
          </div>
          <button type='button' className='ed-x' onClick={() => close()} aria-label='Save and close' title='Save and close'>
            <Icon name='x' />
          </button>
        </header>

        <div className='ed-scroll' ref={scrollRef}>
          {typeDef && !typeDef.interactive ? <ReceiptPreview module={module} online={!typeDef.offline} /> : null}

          <div className='ed-body'>
            {saveError ? (
              <div className='ed-banner' role='alert'>
                <Icon name='warning' />
                <span className='t'>{saveError}</span>
              </div>
            ) : null}

            {showBanner && issueCount > 0 ? (
              <div className='ed-banner' role='alert'>
                <Icon name='warning' />
                <span className='t'>{problemsText(issueCount)}</span>
                <button type='button' className='ed-btn sm' onClick={() => close({ anyway: true })}>
                  Close anyway
                </button>
              </div>
            ) : null}

            <Field label='Name' help='Printed at the top of each receipt.' error={nameError} htmlFor='module-name'>
              {({ errorId }) => (
                <div className={`inp${nameError ? ' err' : ''}`}>
                  <input
                    id='module-name'
                    type='text'
                    value={module?.name || ''}
                    onChange={(event) => {
                      markEdited();
                      setModule((prev) => (prev ? { ...prev, name: event.target.value } : prev));
                    }}
                    onBlur={() => setNameTouched(true)}
                    aria-invalid={Boolean(nameError)}
                    aria-describedby={errorId}
                    autoComplete='off'
                  />
                </div>
              )}
            </Field>

            <ModuleConfig
              module={module}
              isNew={isNew}
              validationErrors={validationErrors}
              showValidation={showValidation}
              onUserInteraction={markEdited}
              updateConfig={(field, value) => {
                setModule((prev) => (prev ? { ...prev, config: { ...prev.config, [field]: value } } : prev));
              }}
            />
          </div>

          <div className='ed-del-row'>
            <button type='button' className='ed-btn sm del' onClick={() => onDelete(moduleId)} disabled={isSaving}>
              <Icon name='trash' />
              Delete module
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};

export default EditModuleModal;
