import '$lib/language'; // first: the others may ask for a text
import { mount } from 'svelte';
import App from './App.svelte';
import './app.css';
import { classicAddress } from '$lib/classic';

const classic = classicAddress(location.hash);
if (classic) location.replace(classic);
else mount(App, { target: document.getElementById('app')! });
