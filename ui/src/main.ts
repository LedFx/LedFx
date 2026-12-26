import '$lib/language'; // first: the others may ask for a text
import { mount } from 'svelte';
import App from './App.svelte';
import './app.css';
import { classicAddress } from '$lib/classic';

// Browsers without these run a part of the script, and show the page without its colors, or none of it.
const isNewEnough = CSS.supports('color', 'oklch(0% 0 0)') && 'toSorted' in Array.prototype;
const classic = classicAddress(location.hash);
if (classic || isNewEnough) document.getElementById('not-started')!.remove();
if (classic) location.replace(classic);
else if (isNewEnough) mount(App, { target: document.getElementById('app')! });
