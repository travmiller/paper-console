/*
  Draws a module's settings from its JSON Schema (config_schema) and UI hints (ui_schema).

  The rules, so every module reads the same way:
  - Choices: 2–4 short options are a segmented control; more, or long names, a menu.
    ui:enumHelp explains just the chosen option under it.
  - On/off behaviour is a toggle. Booleans that say what prints are grouped into one
    checklist card with ui:checklist ("What prints", or true for no label).
  - Whole numbers with a small range are a stepper; anything else is a box (ui:unit after it).
  - ui:section starts a titled group. ui:more puts a field under one "More options" row,
    which opens by itself when something inside isn't at its default.
  - ui:optional adds "(optional)" to the label. Help can hold [links](https://…).
  - Errors show once a field has been left, or after trying to close.

  Other hints: ui:widget, ui:showWhen, ui:helpWhen, ui:placeholder, ui:addLabel, ui:emptyText,
  ui:options.labels (short option names), ui:enumIcons (chips).
*/
import React, { useMemo, useState } from 'react';
import Icon from './editor/icons';
import {
  Checklist,
  CopyButton,
  Disclosure,
  Field,
  NoSettings,
  RichText,
  Section,
  Segmented,
  Stepper,
  Toggle,
} from './editor/controls';
import LocationField from './widgets/LocationField';
import KeyValueList from './widgets/KeyValueList';
import PresetSelect from './widgets/PresetSelect';
import WebhookTest from './widgets/WebhookTest';
import AdventureStories from './widgets/AdventureStories';
import CalendarList from './widgets/CalendarList';
import RichTextEditor from './widgets/RichTextEditor';
import ImageWidget from './widgets/ImageWidget';
import { SlackGuide, SlackTest } from './widgets/SlackHelp';
import { EndpointAddress, PrintWebhookGuide } from './widgets/PrintWebhookHelp';
import { generatePrintWebhookToken } from '../utils';
import { FormContext, useForm } from './editor/formContext';

const SEGMENT_MAX_OPTIONS = 4;
const SEGMENT_MAX_LABEL = 14;
const STEPPER_MAX_RANGE = 50;

const optionsFor = (schema, ui = {}) => {
  const labels = ui['ui:options']?.labels || schema.enumNames || [];
  return (schema.enum || []).map((value, index) => ({ value, label: labels[index] ?? String(value) }));
};

const choiceWidget = (schema, ui = {}) => {
  const widget = ui['ui:widget'];
  if (widget === 'select' || widget === 'segmented' || widget === 'chips') return widget;
  const options = optionsFor(schema, ui);
  const short = options.every((option) => String(option.label).length <= SEGMENT_MAX_LABEL);
  return options.length <= SEGMENT_MAX_OPTIONS && short ? 'segmented' : 'select';
};

const isVisible = (ui = {}, value = {}) => {
  if (ui['ui:widget'] === 'hidden') return false;
  const showWhen = ui['ui:showWhen'];
  if (!showWhen) return true;
  const allowed = Array.isArray(showWhen.values)
    ? showWhen.values
    : Object.prototype.hasOwnProperty.call(showWhen, 'value')
      ? [showWhen.value]
      : [];
  return allowed.includes(value?.[showWhen.field]);
};

const isEmptyValue = (value) =>
  value === undefined ||
  value === null ||
  value === '' ||
  (Array.isArray(value) && value.length === 0) ||
  (typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length === 0);

const differsFromDefault = (schema, value) => {
  if (isEmptyValue(value)) return false;
  if (schema.default === undefined) return true;
  return JSON.stringify(value) !== JSON.stringify(schema.default);
};

const valueOrDefault = (schema, value) => (value === undefined ? schema.default : value);

/** One line for the More options summary: "Headers: 1", "Sign-in: None". */
const summarize = (schema, ui, value) => {
  const label = ui['ui:summary'] || schema.title;
  const current = valueOrDefault(schema, value);
  let text;
  if (schema.enum) {
    text = optionsFor(schema, ui).find((option) => option.value === current)?.label ?? 'none';
  } else if (schema.type === 'boolean') {
    text = current ? 'on' : 'off';
  } else if (schema.type === 'object') {
    const count = current ? Object.keys(current).length : 0;
    text = count ? String(count) : 'none';
  } else if (Array.isArray(current)) {
    text = current.length ? String(current.length) : 'none';
  } else if (schema.type === 'integer' || schema.type === 'number') {
    text = current === undefined ? 'none' : `${current}${ui['ui:unit'] ? ` ${ui['ui:unit']}` : ''}`;
  } else {
    text = current ? String(current) : 'none';
  }
  return `${label}: ${text}`;
};

/**
 * Lay the visible fields out as blocks: sections, single fields, checklist groups and the
 * one More options group.
 */
const layoutBlocks = (schema, uiSchema, value) => {
  const main = [];
  const more = { kind: 'more', blocks: [] };
  Object.entries(schema.properties || {}).forEach(([key, propSchema]) => {
    const ui = uiSchema?.[key] || {};
    if (!isVisible(ui, value)) return;
    if (propSchema.type === 'null' && !ui['ui:widget']) return;

    let target = main;
    if (ui['ui:more']) {
      if (!main.includes(more)) main.push(more);
      target = more.blocks;
    }
    if (ui['ui:section']) target.push({ kind: 'section', title: ui['ui:section'], key: `sec-${key}` });

    const group = ui['ui:checklist'];
    if (group && propSchema.type === 'boolean') {
      const previous = target[target.length - 1];
      if (previous?.kind === 'checklist' && previous.group === group) {
        previous.keys.push(key);
      } else {
        target.push({ kind: 'checklist', group, keys: [key], help: ui['ui:checklistHelp'], key: `ck-${key}` });
      }
      return;
    }
    target.push({ kind: 'field', key });
  });
  return main;
};

const SchemaForm = ({
  schema,
  uiSchema = {},
  formData = {},
  onChange,
  moduleId,
  moduleType,
  moduleName = '',
  isNew = false,
  validationErrors = {},
  showValidation = false,
  onUserInteraction = () => {},
}) => {
  const [touched, setTouched] = useState({});

  const context = useMemo(
    () => ({
      root: formData,
      setRoot: (patch) => {
        onUserInteraction();
        onChange({ ...formData, ...patch });
      },
      moduleId,
      moduleType,
      moduleName,
      isNew,
      errorFor: (path) => (showValidation || touched[path] ? validationErrors[path] || '' : ''),
      touch: (path) => setTouched((current) => (current[path] ? current : { ...current, [path]: true })),
      interact: onUserInteraction,
    }),
    [formData, onChange, moduleId, moduleType, moduleName, isNew, validationErrors, showValidation, touched, onUserInteraction],
  );

  if (!schema) return null;

  return (
    <FormContext.Provider value={context}>
      <ObjectFields schema={schema} uiSchema={uiSchema} value={formData} />
    </FormContext.Provider>
  );
};

const ObjectFields = ({ schema, uiSchema, value }) => {
  const form = useForm();
  const blocks = layoutBlocks(schema, uiSchema, value);
  const hasSettings = blocks.length > 0;

  if (!hasSettings) return <NoSettings />;

  return blocks.map((block) => <Block key={block.key || block.kind} block={block} schema={schema} uiSchema={uiSchema} value={value} form={form} />);
};

const Block = ({ block, schema, uiSchema, value, form }) => {
  if (block.kind === 'section') return <Section title={block.title} />;

  if (block.kind === 'checklist') {
    const items = block.keys.map((key) => {
      const propSchema = schema.properties[key];
      return {
        key,
        label: propSchema.title || key,
        help: propSchema.description,
        checked: Boolean(valueOrDefault(propSchema, value?.[key])),
      };
    });
    const error = block.keys.map((key) => form.errorFor(key)).find(Boolean);
    const label = block.group === true ? '' : block.group;
    return (
      <Field label={label} help={block.help} error={error} as='fieldset'>
        <Checklist
          label={label || 'What prints'}
          items={items}
          error={error}
          onToggle={(key) => {
            block.keys.forEach((k) => form.touch(k));
            form.setRoot({ [key]: !items.find((item) => item.key === key).checked });
          }}
        />
      </Field>
    );
  }

  if (block.kind === 'more') {
    const fieldKeys = block.blocks.flatMap((inner) => inner.keys || (inner.key && inner.kind === 'field' ? [inner.key] : []));
    const summary = block.blocks
      .map((inner) => {
        if (inner.kind === 'checklist') {
          const on = inner.keys.filter((key) => valueOrDefault(schema.properties[key], value?.[key]));
          return `${inner.group}: ${on.length ? on.map((key) => schema.properties[key].title).join(', ') : 'none'}`;
        }
        if (inner.kind === 'field') {
          return summarize(schema.properties[inner.key], uiSchema?.[inner.key] || {}, value?.[inner.key]);
        }
        return null;
      })
      .filter(Boolean)
      .join(' · ');
    const changed = fieldKeys.some((key) => differsFromDefault(schema.properties[key], value?.[key]));
    const hasError = fieldKeys.some((key) => form.errorFor(key));
    return (
      <Disclosure key={hasError ? 'more-error' : 'more'} title='More options' summary={summary} defaultOpen={changed || hasError}>
        {block.blocks.map((inner) => (
          <Block key={inner.key || inner.kind} block={inner} schema={schema} uiSchema={uiSchema} value={value} form={form} />
        ))}
      </Disclosure>
    );
  }

  const key = block.key;
  return (
    <SchemaField
      name={key}
      schema={schema.properties[key]}
      ui={uiSchema?.[key] || {}}
      value={value?.[key]}
      onChange={(next) => form.setRoot({ [key]: next })}
      optional={Boolean(uiSchema?.[key]?.['ui:optional'])}
    />
  );
};

const helpFor = (schema, ui, root) => {
  const when = ui['ui:helpWhen'];
  if (when) {
    const help = when.help?.[root?.[when.field] ?? ''];
    if (help !== undefined) return help;
  }
  return schema.description;
};

const SchemaField = ({ name, schema, ui, value, onChange, optional }) => {
  const form = useForm();
  const widget = ui['ui:widget'];
  const label = schema.title || name;
  const help = helpFor(schema, ui, form.root);
  const error = form.errorFor(name);
  const inputId = `f-${name}`;
  const placeholder = ui['ui:placeholder'];
  const leave = () => form.touch(name);

  // Fields that only draw something (no value of their own)
  switch (widget) {
    case 'endpoint-address':
      return <EndpointAddress label={label} />;
    case 'print-webhook-help':
      return <PrintWebhookGuide title={label} openAtFirst={form.isNew} />;
    case 'slack-help':
      return <SlackGuide title={label} />;
    case 'slack-test':
      return <SlackTest />;
    case 'webhook-test':
      return <WebhookTest formData={form.root} />;
    case 'guide':
      return <Guide title={label} options={ui['ui:options'] || {}} />;
    default:
      break;
  }

  switch (widget) {
    case 'location':
      return (
        <LocationField
          label={label}
          value={value}
          inheritOnly={Boolean(ui['ui:options']?.inheritOnly)}
          onChange={(next) => {
            onChange(next);
          }}
        />
      );
    case 'adventure-stories':
      return <AdventureStories label={label} schema={schema} value={valueOrDefault(schema, value)} onChange={onChange} />;
    case 'calendar-list':
      return (
        <Field label={label} help={help} error={error}>
          <CalendarList value={value} onChange={onChange} addLabel={ui['ui:addLabel']} emptyText={ui['ui:emptyText']} />
        </Field>
      );
    case 'key-value-list':
      return (
        <Field label={label} help={help} error={error}>
          <KeyValueList key={form.root?.preset || ''} value={value} onChange={onChange} addLabel={ui['ui:addLabel']} />
        </Field>
      );
    case 'preset-select':
      return (
        <Field label={label} help={help} htmlFor={inputId}>
          <PresetSelect
            id={inputId}
            value={value}
            presets={ui['ui:options']?.presets || {}}
            onChange={(presetKey, presetValues) => form.setRoot({ [name]: presetKey, ...presetValues })}
          />
        </Field>
      );
    case 'image':
      return (
        <Field label={label} help={help} error={error}>
          <ImageWidget value={value} onChange={onChange} uiSchema={ui} />
        </Field>
      );
    case 'richtext':
      return (
        <Field label={label} help={help}>
          <RichTextEditor value={value} onChange={onChange} placeholder={placeholder} />
        </Field>
      );
    default:
      break;
  }

  // Lists
  if (schema.type === 'array') {
    if (widget === 'checkboxes' && Array.isArray(schema.items?.enum)) {
      const options = optionsFor(schema.items, ui.items || {});
      const selected = Array.isArray(value) ? value : [];
      return (
        <Field label={label} help={help} error={error} as='fieldset'>
          <Checklist
            label={label}
            error={error}
            items={options.map((option) => ({ key: option.value, label: option.label, checked: selected.includes(option.value) }))}
            onToggle={(key) => {
              leave();
              onChange(
                selected.includes(key)
                  ? selected.filter((item) => item !== key)
                  : options.map((option) => option.value).filter((item) => item === key || selected.includes(item)),
              );
            }}
          />
        </Field>
      );
    }
    return (
      <Field label={label} help={help} error={error}>
        <StringList
          value={value}
          onChange={onChange}
          addLabel={ui['ui:addLabel']}
          emptyText={ui['ui:emptyText']}
          placeholder={ui.items?.['ui:placeholder']}
          maxItems={schema.maxItems}
          name={name}
        />
      </Field>
    );
  }

  // Choices
  if (schema.enum) {
    const options = optionsFor(schema, ui);
    const current = valueOrDefault(schema, value);
    const kind = choiceWidget(schema, ui);
    const optionHelp = ui['ui:enumHelp']?.[current];
    if (kind === 'segmented') {
      return (
        <Field label={label} help={help} error={error}>
          <Segmented label={label} options={options} value={current} onChange={onChange} />
          {optionHelp ? <p className='seg-h'><RichText text={optionHelp} /></p> : null}
        </Field>
      );
    }
    if (kind === 'chips') {
      const icons = ui['ui:enumIcons'] || {};
      return (
        <Field label={label} help={help} error={error}>
          <div className='chips' role='radiogroup' aria-label={label}>
            {options.map((option) => (
              <button
                key={option.value}
                type='button'
                role='radio'
                aria-checked={option.value === current}
                className={option.value === current ? 'on' : ''}
                onClick={() => onChange(option.value)}
              >
                <Icon name={icons[option.value]} />
                {option.label}
              </button>
            ))}
          </div>
        </Field>
      );
    }
    const known = options.some((option) => option.value === current);
    return (
      <Field label={label} help={help} error={error} htmlFor={inputId}>
        {({ errorId }) => (
          <>
          <div className={`inp sel${error ? ' err' : ''}`}>
            <select id={inputId} value={current ?? ''} onChange={(event) => onChange(event.target.value)} aria-describedby={errorId} aria-invalid={Boolean(error)}>
              {!known ? <option value={current ?? ''}>{current ? String(current) : 'Choose…'}</option> : null}
              {options.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <Icon name='caret-down' className='ic car' />
          </div>
          {optionHelp ? <p className='seg-h'><RichText text={optionHelp} /></p> : null}
          </>
        )}
      </Field>
    );
  }

  if (schema.type === 'boolean') {
    return <Toggle label={label} help={help} checked={Boolean(valueOrDefault(schema, value))} onChange={(next) => { leave(); onChange(next); }} />;
  }

  if (schema.type === 'integer' || schema.type === 'number') {
    const hasRange = typeof schema.minimum === 'number' && typeof schema.maximum === 'number';
    if (widget !== 'number' && !ui['ui:unit'] && hasRange && schema.type === 'integer' && schema.maximum - schema.minimum <= STEPPER_MAX_RANGE) {
      return (
        <Field label={label} help={help} error={error}>
          <Stepper label={label} value={valueOrDefault(schema, value)} min={schema.minimum} max={schema.maximum} onChange={onChange} />
        </Field>
      );
    }
    return <NumberField name={name} schema={schema} ui={ui} label={label} help={help} error={error} value={value} onChange={onChange} optional={optional} onLeave={leave} />;
  }

  if (schema.type === 'object') {
    // Nested objects without a widget: draw their fields in place.
    return <ObjectFields schema={schema} uiSchema={ui} value={value || {}} />;
  }

  // Text
  if (widget === 'password') {
    return (
      <Field label={label} optional={optional} help={help} error={error} htmlFor={inputId}>
        {({ errorId }) => (
          <SecretInput
            id={inputId}
            value={value ?? ''}
            placeholder={placeholder}
            error={error}
            errorId={errorId}
            copy={Boolean(ui['ui:options']?.copy)}
            regenerate={Boolean(ui['ui:options']?.regenerate)}
            onChange={onChange}
            onBlur={leave}
          />
        )}
      </Field>
    );
  }

  const multiline = widget === 'textarea';
  return (
    <Field label={label} optional={optional} help={help} error={error} htmlFor={inputId}>
      {({ errorId }) => (
        <div className={`inp${error ? ' err' : ''}`}>
          {multiline ? (
            <textarea
              id={inputId}
              value={value ?? ''}
              placeholder={placeholder}
              rows={ui['ui:options']?.rows || 4}
              onChange={(event) => onChange(event.target.value)}
              onBlur={leave}
              aria-invalid={Boolean(error)}
              aria-describedby={errorId}
            />
          ) : (
            <input
              id={inputId}
              type='text'
              value={value ?? ''}
              placeholder={placeholder}
              onChange={(event) => onChange(event.target.value)}
              onBlur={leave}
              aria-invalid={Boolean(error)}
              aria-describedby={errorId}
              autoComplete='off'
              spellCheck={false}
            />
          )}
        </div>
      )}
    </Field>
  );
};

const NumberField = ({ name, schema, ui, label, help, error, value, onChange, optional, onLeave }) => {
  const [draft, setDraft] = useState(null);
  const shown = draft ?? (valueOrDefault(schema, value) ?? '');
  const inputId = `f-${name}`;
  const commit = () => {
    onLeave();
    if (draft === null) return;
    const parsed = schema.type === 'integer' ? parseInt(draft, 10) : parseFloat(draft);
    setDraft(null);
    if (!Number.isFinite(parsed)) {
      onChange(undefined);
      return;
    }
    let next = parsed;
    if (typeof schema.minimum === 'number') next = Math.max(schema.minimum, next);
    if (typeof schema.maximum === 'number') next = Math.min(schema.maximum, next);
    onChange(next);
  };
  return (
    <Field label={label} optional={optional} help={help} error={error} htmlFor={inputId}>
      {({ errorId }) => (
        <div className={`inp unit${error ? ' err' : ''}`}>
          <input
            id={inputId}
            type='text'
            inputMode='numeric'
            value={shown}
            onChange={(event) => setDraft(event.target.value.replace(/[^\d.-]/g, ''))}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.key === 'Enter') event.currentTarget.blur();
            }}
            aria-invalid={Boolean(error)}
            aria-describedby={errorId}
          />
          {ui['ui:unit'] ? <span className='unit-tag'>{ui['ui:unit']}</span> : null}
        </div>
      )}
    </Field>
  );
};

/** A password or token: an eye inside the box; Copy and New only where you copy it out. */
const SecretInput = ({ id, value, placeholder, error, errorId, copy = false, regenerate = false, onChange, onBlur }) => {
  const [revealed, setRevealed] = useState(false);
  const box = (
    <div className={`inp${error ? ' err' : ''}`}>
      <input
        id={id}
        type={revealed ? 'text' : 'password'}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        onBlur={onBlur}
        aria-invalid={Boolean(error)}
        aria-describedby={errorId}
        autoComplete='off'
        spellCheck={false}
      />
      <button type='button' className='eye' onClick={() => setRevealed((current) => !current)} aria-label={revealed ? 'Hide' : 'Show'} title={revealed ? 'Hide' : 'Show'}>
        <Icon name={revealed ? 'eye-slash' : 'eye'} />
      </button>
    </div>
  );
  if (!copy && !regenerate) return box;
  return (
    <div className='f-row'>
      {box}
      {copy ? <CopyButton text={value} /> : null}
      {regenerate ? (
        <button type='button' className='ed-btn sm' onClick={() => onChange(generatePrintWebhookToken())} title='Make a new token. Senders using the old one stop working.'>
          <Icon name='arrows-clockwise' />
          New
        </button>
      ) : null}
    </div>
  );
};

/** A list of plain values (feed links): one row each, remove at the end of the row. */
const StringList = ({ value, onChange, addLabel = 'Add', emptyText, placeholder, maxItems, name }) => {
  const form = useForm();
  const items = Array.isArray(value) ? value : [];
  const full = Boolean(maxItems) && items.length >= maxItems;
  return (
    <>
      {items.length ? (
        <div className='rowlist'>
          {items.map((item, index) => {
            const error = form.errorFor(`${name}.${index}`);
            return (
              <div key={index} className={`lrow${error ? ' err' : ''}`}>
                <div className='body'>
                  <input
                    type='text'
                    value={item ?? ''}
                    placeholder={placeholder}
                    aria-label={`${addLabel.replace(/^Add an? /i, '')} ${index + 1}`}
                    onChange={(event) => onChange(items.map((current, i) => (i === index ? event.target.value : current)))}
                    autoComplete='off'
                    spellCheck={false}
                  />
                </div>
                <button type='button' className='rm' aria-label='Remove' title='Remove' onClick={() => onChange(items.filter((_, i) => i !== index))}>
                  <Icon name='x' />
                </button>
              </div>
            );
          })}
        </div>
      ) : emptyText ? (
        <div className='empty'>{emptyText}</div>
      ) : null}
      {full ? (
        <p className='limit'>That's the most this list can hold.</p>
      ) : (
        <button type='button' className='add' onClick={() => onChange([...items, ''])}>
          <Icon name='plus' />
          {addLabel}
        </button>
      )}
    </>
  );
};

/** A how-to that opens in place; open at first while what it explains isn't set up. */
const Guide = ({ title, options }) => {
  const form = useForm();
  const openWhenEmpty = options.openWhenEmpty;
  const defaultOpen = openWhenEmpty ? isEmptyValue(form.root?.[openWhenEmpty]) : Boolean(options.open);
  return (
    <Disclosure title={title} defaultOpen={defaultOpen}>
      <ol className='steps'>
        {(options.steps || []).map((step) => (
          <li key={step}>
            <RichText text={step} />
          </li>
        ))}
      </ol>
    </Disclosure>
  );
};

export default SchemaForm;
