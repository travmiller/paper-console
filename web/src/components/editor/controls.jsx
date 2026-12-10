/*
  The small parts every module editor is built from: a field (label, help, control, error),
  segmented choices, toggles, steppers, checklists, sections, disclosures and copy buttons.
  Styles are in editor.css.
*/
import React, { useId, useState } from 'react';
import Icon from './icons';
import { copyToClipboard } from './clipboard';

const LINK_PATTERN = /\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s)]+[^\s).,])/g;

/** Help text with real links: [label](https://…) or a bare https:// address. */
export const RichText = ({ text }) => {
  if (!text) return null;
  const parts = [];
  let last = 0;
  for (const match of text.matchAll(LINK_PATTERN)) {
    if (match.index > last) parts.push(text.slice(last, match.index));
    const href = match[2] || match[3];
    parts.push(
      <a key={match.index} href={href} target='_blank' rel='noreferrer'>
        {match[1] || href.replace(/^https?:\/\//, '').replace(/\/$/, '')}
      </a>,
    );
    last = match.index + match[0].length;
  }
  if (last < text.length) parts.push(text.slice(last));
  return <>{parts}</>;
};

export const FieldError = ({ id, children, top = false }) =>
  children ? (
    <p id={id} className={`f-err${top ? ' top' : ''}`} role='alert'>
      <Icon name='warning' />
      <span>{children}</span>
    </p>
  ) : null;

/**
 * Label, then a line or two of help, then the control. An error shows under the control
 * and takes the help's place.
 */
export const Field = ({ label, optional = false, help, error, htmlFor, children, as = 'div' }) => {
  const errorId = useId();
  const Wrapper = as;
  return (
    <Wrapper className='f'>
      {label ? (
        <label className='f-l' htmlFor={htmlFor}>
          {label}
          {optional ? <span className='opt'> (optional)</span> : null}
        </label>
      ) : null}
      {help && !error ? (
        <p className='f-h'>
          <RichText text={help} />
        </p>
      ) : null}
      <div className='f-c'>{typeof children === 'function' ? children({ errorId: error ? errorId : undefined }) : children}</div>
      <FieldError id={errorId}>{error}</FieldError>
    </Wrapper>
  );
};

export const Segmented = ({ options, value, onChange, label }) => (
  <div className='seg' role='radiogroup' aria-label={label}>
    {options.map((option) => (
      <button
        key={String(option.value)}
        type='button'
        role='radio'
        aria-checked={option.value === value}
        className={option.value === value ? 'on' : ''}
        onClick={() => onChange(option.value)}
      >
        {option.label}
      </button>
    ))}
  </div>
);

export const Toggle = ({ label, help, checked, onChange }) => {
  const id = useId();
  return (
    <div className='f'>
      <div className='trow' onClick={() => onChange(!checked)}>
        <div className='t'>
          <span className='f-l' id={id} style={{ marginBottom: 0 }}>
            {label}
          </span>
          {help ? (
            <p className='f-h'>
              <RichText text={help} />
            </p>
          ) : null}
        </div>
        <button
          type='button'
          role='switch'
          aria-checked={Boolean(checked)}
          aria-labelledby={id}
          className='sw'
          onClick={(event) => {
            event.stopPropagation();
            onChange(!checked);
          }}
        />
      </div>
    </div>
  );
};

export const Stepper = ({ value, min, max, step = 1, onChange, label }) => {
  const current = Number.isFinite(value) ? value : min;
  const clamp = (next) => Math.min(max, Math.max(min, next));
  return (
    <div className='step' role='group' aria-label={label}>
      <button type='button' aria-label='Fewer' disabled={current <= min} onClick={() => onChange(clamp(current - step))}>
        <Icon name='minus' />
      </button>
      <output aria-live='polite'>{current}</output>
      <button type='button' aria-label='More' disabled={current >= max} onClick={() => onChange(clamp(current + step))}>
        <Icon name='plus' />
      </button>
    </div>
  );
};

/** A card of ticks: what goes on the receipt. items: [{ key, label, help, checked }] */
export const Checklist = ({ items, onToggle, error, label }) => (
  <div className={`card${error ? ' err' : ''}`} role='group' aria-label={label}>
    {items.map((item) => (
      <label key={item.key} className='ck'>
        <input type='checkbox' checked={Boolean(item.checked)} onChange={() => onToggle(item.key)} />
        <span className='box'>
          <Icon name='check' weight='bold' />
        </span>
        <span>
          <span className='n'>{item.label}</span>
          {item.help ? <span className='h' style={{ display: 'block' }}>{item.help}</span> : null}
        </span>
      </label>
    ))}
  </div>
);

export const Section = ({ title }) => <h4 className='sec'>{title}</h4>;

/** A row that opens in place: More options, How-to guides. */
export const Disclosure = ({ title, summary, defaultOpen = false, children }) => {
  const [open, setOpen] = useState(defaultOpen);
  return (
    <details className='dis' open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <span className='t'>
          <b>{title}</b>
          {summary ? <small>{summary}</small> : null}
        </span>
        <Icon name='caret-down' className='ic car' />
      </summary>
      {open ? <div className='in'>{children}</div> : null}
    </details>
  );
};

export const CopyButton = ({ text, label = 'Copy', className = 'ed-btn sm', disabled = false }) => {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type='button'
      className={className}
      disabled={disabled || !text}
      onClick={async () => {
        try {
          await copyToClipboard(text);
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1400);
        } catch (error) {
          console.error('Copy failed:', error);
        }
      }}
    >
      <Icon name={copied ? 'check' : 'copy'} />
      {copied ? 'Copied' : label}
    </button>
  );
};

export const NoSettings = () => (
  <div className='noset'>
    <Icon name='info' />
    <span>Nothing else to set up. Press Print to try it, or turn the dial to its channel.</span>
  </div>
);
