import { ref } from 'vue'

export type ThemeMode = 'light' | 'dark'

const currentTheme = ref<ThemeMode>('light')
const cvdMode = ref(false)
let initialized = false

const DEFAULT_THEME: ThemeMode = 'light'

function applyCvd(on: boolean) {
  cvdMode.value = on
  if (typeof document !== 'undefined') {
    const el = document.documentElement
    if (on) el.setAttribute('data-cvd', 'true')
    else el.removeAttribute('data-cvd')
    try {
      localStorage.setItem('astra_cvd', on ? '1' : '0')
    } catch {
      // ignore
    }
  }
}

export function useTheme() {
  function applyTheme(theme: ThemeMode = DEFAULT_THEME) {
    currentTheme.value = theme
    if (typeof document !== 'undefined') {
      const el = document.documentElement
      el.setAttribute('data-theme', theme)
      if (theme === 'light') {
        el.classList.add('light')
        el.classList.remove('dark')
      } else {
        el.classList.add('dark')
        el.classList.remove('light')
      }
      el.style.colorScheme = theme
      document
        .querySelector('meta[name="theme-color"]')
        ?.setAttribute('content', theme === 'light' ? '#ffffff' : '#0a0a0b')
      try {
        localStorage.setItem('astra_theme', theme)
        localStorage.setItem('astra_theme_v3', theme)
      } catch {
        // ignore
      }
    }
  }

  function toggleTheme() {
    applyTheme(currentTheme.value === 'dark' ? 'light' : 'dark')
  }

  function initTheme() {
    if (initialized) return
    initialized = true
    let savedTheme: ThemeMode = DEFAULT_THEME
    if (typeof document !== 'undefined') {
      try {
        if (localStorage.getItem('astra_cvd') === '1') applyCvd(true)
        // v3 起默认浅色；旧键（astra_theme / astra_theme_v2）只清理不继承，
        // 保证老用户一次性切到新品牌默认主题，之后的选择照常持久化。
        const storedV3 = localStorage.getItem('astra_theme_v3')
        if (storedV3 === 'dark' || storedV3 === 'light') {
          savedTheme = storedV3
        } else {
          localStorage.removeItem('astra_theme')
          localStorage.removeItem('astra_theme_v2')
          localStorage.setItem('astra_theme_v3', DEFAULT_THEME)
          savedTheme = DEFAULT_THEME
        }
      } catch {
        // fallback
      }
    }
    applyTheme(savedTheme)
  }

  return {
    theme: currentTheme,
    toggleTheme,
    setTheme: applyTheme,
    initTheme,
    cvd: cvdMode,
    setCvd: applyCvd,
    toggleCvd: () => applyCvd(!cvdMode.value),
  }
}
