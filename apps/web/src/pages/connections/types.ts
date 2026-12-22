export interface Conn {
  name: string;
  connection_type: string;
  options: Record<string, any>;
  password_set: boolean;
  owner: string;
  comment: string | null;
  created_at: string;
  updated_at: string;
}
export interface TypeInfo {
  type: string;
  port: number | null;
  label: string;
  extras: string[];
}
