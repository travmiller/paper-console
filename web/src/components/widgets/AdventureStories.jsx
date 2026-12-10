import React, { useCallback, useEffect, useState } from 'react';
import { adminAuthFetch } from '../../lib/adminAuthFetch';
import { useForm } from '../editor/formContext';

const CHOOSE = 'choose';

/**
 * One list of stories: pick which one plays, see how far you are in each, and restart a
 * story you've begun. Endings found are kept.
 */
const AdventureStories = ({ label, schema, value, onChange }) => {
  const { moduleId } = useForm();
  const [progress, setProgress] = useState({});
  const [busy, setBusy] = useState(null);
  const [restarted, setRestarted] = useState(null);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    if (!moduleId) return;
    try {
      const response = await adminAuthFetch(`/api/modules/${moduleId}/adventure-progress`);
      if (!response.ok) throw new Error();
      const data = await response.json();
      setProgress(Object.fromEntries((data.stories || []).map((story) => [story.id, story])));
    } catch {
      setError('Couldn’t load how far you are in each story.');
    }
  }, [moduleId]);

  useEffect(() => {
    load();
  }, [load]);

  const restart = async (story) => {
    if (!window.confirm(`Restart ${story.title}? You'll lose your place in the story. Endings you've found are kept.`)) return;
    setBusy(story.id);
    setError('');
    try {
      const response = await adminAuthFetch(`/api/modules/${moduleId}/actions/restart`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ story: story.id }),
      });
      if (!response.ok) throw new Error();
      setRestarted(story.id);
      setTimeout(() => setRestarted(null), 2000);
      await load();
    } catch {
      setError(`Couldn’t restart ${story.title}.`);
    } finally {
      setBusy(null);
    }
  };

  const options = (schema.enum || []).map((id, index) => ({ id, title: schema.enumNames?.[index] ?? id }));

  return (
    <fieldset className='f'>
      <legend className='f-l'>{label}</legend>
      <div className='card f-c' role='radiogroup' aria-label={label}>
        {options.map((option) => {
          const story = progress[option.id];
          const meta =
            option.id === CHOOSE
              ? 'A menu of stories prints on the device.'
              : story
                ? `${story.status_label} · ${story.endings_found} of ${story.endings_total} endings found`
                : '';
          return (
            <label key={option.id} className='story'>
              <input type='radio' name='adventure-story' checked={value === option.id} onChange={() => onChange(option.id)} />
              <span className='radio' />
              <span className='t'>
                <b>{option.title}</b>
                {meta ? <small>{meta}</small> : null}
              </span>
              {restarted === option.id ? (
                <span className='done'>Restarted</span>
              ) : story?.can_restart ? (
                <button
                  type='button'
                  className='lnk'
                  disabled={busy !== null}
                  onClick={(event) => {
                    event.preventDefault();
                    restart(story);
                  }}
                >
                  {busy === option.id ? 'Restarting…' : 'Restart'}
                </button>
              ) : null}
            </label>
          );
        })}
      </div>
      {error ? <p className='f-err'>{error}</p> : null}
    </fieldset>
  );
};

export default AdventureStories;
