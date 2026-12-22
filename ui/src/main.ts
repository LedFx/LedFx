import { mount } from 'svelte';
import App from './App.svelte';
import './app.css';
import { classicAddress } from '$lib/classic';
import { getLocale } from '$lib/paraglide/runtime.js';

document.documentElement.lang = getLocale();

const classic = classicAddress(location.hash);
if (classic) location.replace(classic);
else mount(App, { target: document.getElementById('app')! });
