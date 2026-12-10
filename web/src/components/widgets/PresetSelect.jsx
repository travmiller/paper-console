import React from 'react';
import Icon from '../editor/icons';

/**
 * A menu of starting points that fill in the other fields (Webhook's "Start from").
 * onChange(presetKey, valuesToApply)
 */
const PresetSelect = ({ id, value, onChange, presets = {} }) => (
  <div className='inp sel'>
    <select
      id={id}
      value={value || 'custom'}
      onChange={(event) => {
        const key = event.target.value;
        const preset = presets[key];
        if (!preset) {
          onChange(key, {});
          return;
        }
        const { label: _label, values, ...rest } = preset;
        onChange(key, values || rest);
      }}
    >
      {Object.entries(presets).map(([key, preset]) => (
        <option key={key} value={key}>
          {preset.label || key}
        </option>
      ))}
    </select>
    <Icon name='caret-down' className='ic car' />
  </div>
);

export default PresetSelect;
