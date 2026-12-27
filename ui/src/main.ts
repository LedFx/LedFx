import '$lib/language'; // first: the others may ask for a text
import { mount } from 'svelte';
import App from './App.svelte';
import './app.css';

// Browsers without these run a part of the script, and show the page without its colors, or none of it.
if (CSS.supports('color', 'oklch(0% 0 0)') && 'toSorted' in Array.prototype) {
	document.getElementById('not-started')!.remove();
	mount(App, { target: document.getElementById('app')! });
}
