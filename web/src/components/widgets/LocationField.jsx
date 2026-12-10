import React, { useEffect, useRef, useState } from 'react';
import Icon from '../editor/icons';
import { adminAuthFetch } from '../../lib/adminAuthFetch';

let generalLocation = null;

const loadGeneralLocation = () => {
  if (!generalLocation) {
    generalLocation = adminAuthFetch('/api/settings')
      .then((response) => (response.ok ? response.json() : {}))
      .then((data) => ({ city_name: data.city_name, state: data.state }))
      .catch(() => {
        generalLocation = null;
        return {};
      });
  }
  return generalLocation;
};

const placeName = (location) =>
  [location?.city_name, location?.state].filter(Boolean).join(', ');

/** Open General settings, where PC-1's own location lives. App.jsx listens for this. */
const openGeneralSettings = () => window.dispatchEvent(new CustomEvent('pc1:open-general-settings'));

/**
 * The place a module uses. By default that's the location in General settings; Weather can
 * use a different place (value holds it), and go back.
 */
const LocationField = ({ label, value, onChange, inheritOnly = false }) => {
  const [general, setGeneral] = useState(null);
  const [searching, setSearching] = useState(false);
  const override = !inheritOnly && value && value.city_name;

  useEffect(() => {
    let alive = true;
    loadGeneralLocation().then((location) => alive && setGeneral(location));
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div className='f'>
      <span className='f-l'>{label}</span>
      <div className='card f-c'>
        <div className='loc'>
          <Icon name='map-pin' />
          <div className='t'>
            <b>{override ? placeName(value) : placeName(general) || '…'}</b>
            <small>{override ? 'Just for this module' : 'From General settings'}</small>
          </div>
          {inheritOnly ? (
            <button type='button' className='lnk' onClick={openGeneralSettings}>
              Change
            </button>
          ) : override ? (
            <button type='button' className='lnk' onClick={() => onChange({})}>
              Use General settings
            </button>
          ) : !searching ? (
            <button type='button' className='lnk' onClick={() => setSearching(true)}>
              Use a different place
            </button>
          ) : null}
        </div>
      </div>
      {searching && !override ? (
        <CitySearch
          onPick={(location) => {
            setSearching(false);
            onChange(location);
          }}
          onCancel={() => setSearching(false)}
        />
      ) : null}
    </div>
  );
};

const CitySearch = ({ onPick, onCancel }) => {
  const [term, setTerm] = useState('');
  const [results, setResults] = useState([]);
  const [busy, setBusy] = useState(false);
  const timer = useRef(null);
  const box = useRef(null);

  useEffect(() => () => clearTimeout(timer.current), []);

  const search = (next) => {
    setTerm(next);
    clearTimeout(timer.current);
    if (next.trim().length < 2) {
      setResults([]);
      return;
    }
    timer.current = setTimeout(async () => {
      setBusy(true);
      try {
        const response = await fetch(`/api/location/search?q=${encodeURIComponent(next)}&limit=20&use_api=false`);
        const data = await response.json();
        setResults(data.results || []);
      } catch {
        setResults([]);
      } finally {
        setBusy(false);
      }
    }, 300);
  };

  return (
    <div className='search' ref={box}>
      <div className='inp'>
        <Icon name='magnifying-glass' />
        <input
          type='text'
          value={term}
          autoFocus
          placeholder='Search for a city'
          aria-label='Search for a city'
          onChange={(event) => search(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.stopPropagation();
              onCancel();
            }
          }}
          autoComplete='off'
        />
        {busy ? <span className='unit-tag'>Searching…</span> : null}
        <button type='button' className='eye' aria-label='Cancel' onClick={onCancel}>
          <Icon name='x' />
        </button>
      </div>
      {results.length ? (
        <ul>
          {results.map((result) => (
            <li key={result.id}>
              <button
                type='button'
                onClick={() =>
                  onPick({
                    city_name: result.city || result.name,
                    latitude: result.latitude,
                    longitude: result.longitude,
                    timezone: result.timezone,
                    state: result.state,
                    zipcode: result.zipcode,
                  })
                }
              >
                <span>{result.name}</span>
                <small>{[result.state, result.country_code !== 'US' ? result.country_code : null].filter(Boolean).join(' · ')}</small>
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
};

export default LocationField;
