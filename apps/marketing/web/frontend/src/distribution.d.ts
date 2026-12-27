declare module 'virtual:distribution-notices' {
  const distribution: {
    version: string
    source: string
    notices: { path: string; label: string; text: string }[]
  }
  export default distribution
}
