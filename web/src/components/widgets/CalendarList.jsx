import React from 'react';
import Icon from '../editor/icons';

/** Calendars: one row each, the name over its iCal link, remove at the end of the row. */
const CalendarList = ({ value, onChange, addLabel = 'Add a calendar', emptyText }) => {
  const items = Array.isArray(value) ? value : [];
  const update = (index, patch) => onChange(items.map((item, i) => (i === index ? { ...item, ...patch } : item)));

  return (
    <>
      {items.length ? (
        <div className='rowlist'>
          {items.map((item, index) => (
            <div key={index} className='lrow'>
              <div className='body two'>
                <input
                  className='name'
                  type='text'
                  value={item?.name ?? ''}
                  placeholder={`Calendar ${index + 1}`}
                  aria-label={`Calendar ${index + 1} name`}
                  onChange={(event) => update(index, { name: event.target.value })}
                  autoComplete='off'
                />
                <input
                  className='link'
                  type='text'
                  value={item?.url ?? ''}
                  placeholder='Paste the iCal link (https://…/basic.ics)'
                  aria-label={`Calendar ${index + 1} iCal link`}
                  onChange={(event) => update(index, { url: event.target.value })}
                  autoComplete='off'
                  spellCheck={false}
                />
              </div>
              <button type='button' className='rm' aria-label='Remove calendar' title='Remove' onClick={() => onChange(items.filter((_, i) => i !== index))}>
                <Icon name='x' />
              </button>
            </div>
          ))}
        </div>
      ) : emptyText ? (
        <div className='empty'>{emptyText}</div>
      ) : null}
      <button type='button' className='add' onClick={() => onChange([...items, { name: '', url: '' }])}>
        <Icon name='plus' />
        {addLabel}
      </button>
    </>
  );
};

export default CalendarList;
