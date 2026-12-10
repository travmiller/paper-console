import React, { useState } from 'react';
import Icon from '../editor/icons';

/** Name/value pairs (HTTP headers): one row each, remove at the end of the row. */
const KeyValueList = ({ value = {}, onChange, addLabel = 'Add', keyLabel = 'Name', valueLabel = 'Value' }) => {
  // Rows are kept locally so a half-typed row (no name yet) doesn't vanish.
  const [items, setItems] = useState(() => Object.entries(value || {}).map(([key, val]) => ({ key, value: val })));

  const commit = (next) => {
    setItems(next);
    const dict = {};
    next.forEach((item) => {
      if (item.key.trim()) dict[item.key.trim()] = item.value;
    });
    onChange(dict);
  };

  return (
    <>
      {items.length ? (
        <div className='rowlist'>
          {items.map((item, index) => (
            <div key={index} className='lrow'>
              <div className='body kv'>
                <input
                  type='text'
                  value={item.key}
                  placeholder={keyLabel}
                  aria-label={`${keyLabel} ${index + 1}`}
                  onChange={(event) => commit(items.map((current, i) => (i === index ? { ...current, key: event.target.value } : current)))}
                  autoComplete='off'
                  spellCheck={false}
                />
                <input
                  type='text'
                  value={item.value}
                  placeholder={valueLabel}
                  aria-label={`${valueLabel} ${index + 1}`}
                  onChange={(event) => commit(items.map((current, i) => (i === index ? { ...current, value: event.target.value } : current)))}
                  autoComplete='off'
                  spellCheck={false}
                />
              </div>
              <button type='button' className='rm' aria-label='Remove' title='Remove' onClick={() => commit(items.filter((_, i) => i !== index))}>
                <Icon name='x' />
              </button>
            </div>
          ))}
        </div>
      ) : null}
      <button type='button' className='add' onClick={() => setItems([...items, { key: '', value: '' }])}>
        <Icon name='plus' />
        {addLabel}
      </button>
    </>
  );
};

export default KeyValueList;
