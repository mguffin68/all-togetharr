export interface RootFolder {
  id: number;
  path: string;
  accessible: boolean;
  free_space: number | null;
  total_space: number | null;
}

export interface RootFoldersResponse {
  items: RootFolder[];
}

export interface TitleItem {
  id: number;
  name: string;
  poster_path: string | null;
  poster_url: string | null;
}
