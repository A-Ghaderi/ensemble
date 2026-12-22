export async function notify(to: string, id: string): Promise<boolean> {
  return to.length > 0 && id.length > 0;
}
